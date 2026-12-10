/**
 * Serverless function: records someone who asked to be told when the new
 * series goes up.
 *
 * It does two things with every signup, in this order:
 *
 *   1. Adds the address to the Resend contact list, which is what a
 *      Broadcast is later sent to. This is the part that makes "tell me when
 *      it goes up" actually work: when the series is ready, one Broadcast
 *      from the Resend dashboard reaches everyone who signed up, and Resend
 *      handles the unsubscribe link itself.
 *
 *   2. Emails the artist either way — including when step 1 fails.
 *
 * Step 2 matters more than it looks. Resend is in the middle of moving from
 * per-audience contacts to one global contact list, so the shape of that API
 * can change under us. If it ever does, the signup must not be lost: the
 * address still lands in the inbox, and can be added by hand. A signup form
 * that silently drops people is worse than no form at all.
 *
 * The API key lives only in a Vercel Environment Variable and never reaches
 * the browser. See README.md for the one-time setup.
 */

const TO_EMAIL = 'yehudisart@gmail.com';
const ALLOWED_HOST = 'yehudisjacobs.com';

/* Optional. Set RESEND_AUDIENCE_ID only if this Resend account still uses the
   older per-audience model; the newer global contact list needs no id. */
const AUDIENCE_ID = process.env.RESEND_AUDIENCE_ID || '';

function isAllowedOrigin(req) {
  const check = (val) => {
    if (!val) return false;
    try {
      const host = new URL(val).hostname;
      return host === ALLOWED_HOST || host.endsWith('.' + ALLOWED_HOST)
          || host.endsWith('.vercel.app')
          || host === 'localhost' || host === '127.0.0.1';
    } catch { return false; }
  };
  const origin = req.headers.origin;
  const referer = req.headers.referer;
  if (!origin && !referer) return true; // same-origin requests often omit both
  return check(origin) || check(referer);
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

async function resend(path, apiKey, body) {
  const r = await fetch('https://api.resend.com' + path, {
    method: 'POST',
    headers: {
      Authorization: 'Bearer ' + apiKey,
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(body)
  });
  const text = await r.text();
  return { ok: r.ok, status: r.status, text };
}

module.exports = async (req, res) => {
  if (req.method !== 'POST') {
    res.setHeader('Allow', 'POST');
    return res.status(405).json({ ok: false, error: 'Method not allowed' });
  }
  if (!isAllowedOrigin(req)) {
    return res.status(403).json({ ok: false, error: 'Forbidden' });
  }

  let body = req.body;
  if (typeof body === 'string') {
    try { body = JSON.parse(body); } catch { body = {}; }
  }
  body = body || {};

  const email = String(body.email || '').trim().toLowerCase();
  const source = String(body.source || 'site').slice(0, 40);

  if (!EMAIL_RE.test(email) || email.length > 320) {
    return res.status(400).json({ ok: false, error: 'Please check that email address.' });
  }

  const apiKey = process.env.RESEND_API_KEY;
  if (!apiKey) {
    console.error('subscribe: RESEND_API_KEY is not set');
    return res.status(500).json({ ok: false, error: 'Not available right now.' });
  }

  /* 1. The list the Broadcast will go to. */
  let listed = false;
  let listError = '';
  try {
    const path = AUDIENCE_ID ? `/audiences/${AUDIENCE_ID}/contacts` : '/contacts';
    const r = await resend(path, apiKey, {
      email,
      unsubscribed: false,
      ...(AUDIENCE_ID ? { audience_id: AUDIENCE_ID } : {})
    });
    /* Already on the list is a success as far as the visitor is concerned. */
    listed = r.ok || /already exists|duplicate/i.test(r.text);
    if (!listed) listError = `${r.status} ${r.text}`.slice(0, 300);
  } catch (err) {
    listError = String(err && err.message || err).slice(0, 300);
  }

  /* 2. Tell the artist, whether or not step 1 worked. */
  try {
    await resend('/emails', apiKey, {
      from: 'Yehudis Jacobs Site <onboarding@resend.dev>',
      to: [TO_EMAIL],
      reply_to: email,
      subject: listed
        ? `New signup for the series: ${email}`
        : `New signup for the series: ${email} — ADD BY HAND`,
      html:
        `<p><strong>${escapeHtml(email)}</strong> asked to be told when the new series goes up.</p>` +
        `<p>Signed up from: ${escapeHtml(source)}</p>` +
        (listed
          ? `<p>They have been added to your Resend contact list, so the next Broadcast reaches them. Nothing else to do.</p>`
          : `<p style="color:#8a2b2b"><strong>They were not added to the list automatically.</strong> ` +
            `Please add this address in Resend by hand, or they will not get the announcement.<br>` +
            `Reason: ${escapeHtml(listError || 'unknown')}</p>`)
    });
  } catch (err) {
    console.error('subscribe: notification email failed', err);
    /* If the list worked, the signup is safe even though this email did not. */
    if (!listed) {
      return res.status(500).json({ ok: false, error: 'Not available right now.' });
    }
  }

  if (!listed) console.error('subscribe: contact not added —', listError);

  /* The visitor is on the list one way or the other: either in Resend, or in
     the artist's inbox waiting to be added. Either way they are not lost. */
  return res.status(200).json({ ok: true });
};
