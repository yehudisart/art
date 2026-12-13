#!/usr/bin/env python3
"""
Tell everyone who signed up that new work has gone up.

The site collects signups into a Resend Segment (api/subscribe.js does that).
This script is the other half: it looks at what is in the New Series
collection, works out which of it has never been announced, writes the email
and sends it to that Segment as one Resend Broadcast.

    python3 tools/notify.py            # show what would be sent, send nothing
    python3 tools/notify.py --send     # ask, then actually send it

Nothing is ever sent without --send *and* a typed confirmation. An email
cannot be recalled once it has left, so the quiet default is the safe one.

What it needs in the environment:

    RESEND_API_KEY      required
    RESEND_SEGMENT_ID   required to send — the Segment the signups go into
    RESEND_FROM         optional, e.g. "Yehudis Jacobs <studio@yehudisjacobs.com>"

Works that have been announced are recorded in tools/notified.json, so running
it twice does not mail the same painting twice. This whole folder is listed in
.vercelignore, so none of it is ever served to the public.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, "template.html")
RECORD = os.path.join(HERE, "notified.json")

SITE = "https://yehudisjacobs.com"
COLLECTION_ID = "new-series"
API = "https://api.resend.com"


# ── reading the site ─────────────────────────────────────────────────────────

def collection_paintings(html, cat_id):
    """The paintings listed in one collection of CATEGORIES."""
    start = html.find("id: '%s'" % cat_id)
    if start == -1:
        sys.exit("ERROR: no collection with id '%s' in template.html." % cat_id)

    # from `paintings: [` to its matching `]`
    pstart = html.index("paintings:", start)
    bracket = html.index("[", pstart)
    depth, end = 0, None
    for i in range(bracket, len(html)):
        if html[i] == "[":
            depth += 1
        elif html[i] == "]":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end is None:
        sys.exit("ERROR: could not read the paintings of '%s'." % cat_id)

    out = []
    # Whole objects only, so a field is never paired with its neighbour's value.
    for obj in re.findall(r"\{[^{}]*slug:[^{}]*\}", html[bracket:end]):
        def field(name):
            m = re.search(name + r":\s*'((?:[^'\\]|\\.)*)'", obj)
            return m.group(1).replace("\\'", "'") if m else ""
        if "comingSoon: true" in obj:
            continue          # still veiled on the site; nothing to announce
        out.append({"slug": field("slug"),
                    "title": field("title"),
                    "medium": field("medium")})
    return [p for p in out if p["slug"]]


def already_sent():
    if not os.path.exists(RECORD):
        return []
    try:
        with open(RECORD, encoding="utf-8") as f:
            return json.load(f).get("announced", [])
    except (ValueError, OSError):
        return []


def record(slugs):
    with open(RECORD, "w", encoding="utf-8") as f:
        json.dump({"announced": sorted(set(slugs))}, f, indent=2)
        f.write("\n")


# ── the email ────────────────────────────────────────────────────────────────

# Resend fills these in per recipient. They are passed in as format values
# rather than written inline, because the triple braces they need do not
# survive str.format() intact.
GREETING = "{{{contact.first_name|there}}}"
UNSUBSCRIBE = "{{{RESEND_UNSUBSCRIBE_URL}}}"


def compose(works):
    one = len(works) == 1
    subject = ("A new painting is up — %s" % works[0]["title"]) if one \
        else "The new series has begun — %d new paintings" % len(works)

    rows = "".join(
        '<p style="margin:0 0 1.6rem">'
        '<a href="{site}/gallery#work/{slug}" '
        'style="color:#111;text-decoration:none;font-size:19px">{title}</a><br>'
        '<span style="color:#777;font-size:15px">{medium}</span>'
        '</p>'.format(site=SITE, slug=w["slug"],
                      title=esc(w["title"]), medium=esc(w["medium"]))
        for w in works)

    html = """\
<div style="font-family:Georgia,'Times New Roman',serif;max-width:34rem;
            margin:0 auto;padding:2.5rem 1.5rem;color:#111;line-height:1.7">
  <p style="font-size:16px;margin:0 0 1.8rem">Hello {greeting},</p>
  <p style="font-size:16px;margin:0 0 2rem">{opening}</p>
  {rows}
  <p style="margin:2.4rem 0 0">
    <a href="{site}/gallery#{cat}"
       style="font-size:13px;letter-spacing:.18em;text-transform:uppercase;
              color:#111;border-bottom:1px solid #111;text-decoration:none;
              padding-bottom:3px">See the series</a>
  </p>
  <p style="font-size:15px;color:#777;margin:2.6rem 0 0">— Yehudis</p>
  <p style="font-size:12px;color:#999;margin:2.4rem 0 0;border-top:1px solid #e6e6e6;padding-top:1.2rem">
    You asked to hear when this series went up.
    <a href="{unsub}" style="color:#999">Unsubscribe</a>
  </p>
</div>""".format(
        opening=("The first painting of the new series is up." if one
                 else "The new series has started going up. Here is what is there now."),
        rows=rows, site=SITE, cat=COLLECTION_ID,
        greeting=GREETING, unsub=UNSUBSCRIBE)

    return subject, html


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# ── sending ──────────────────────────────────────────────────────────────────

def post(path, key, payload):
    req = urllib.request.Request(
        API + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": "Bearer " + key,
                 "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:                                # noqa: BLE001
        return 0, str(e)


def main():
    send = "--send" in sys.argv

    with open(TEMPLATE, encoding="utf-8") as f:
        html = f.read()

    works = collection_paintings(html, COLLECTION_ID)
    done = already_sent()
    fresh = [w for w in works if w["slug"] not in done]

    print("New Series holds %d painting(s); %d already announced."
          % (len(works), len(works) - len(fresh)))

    if not works:
        print("\nNothing in the collection yet. Add the paintings to "
              "CATEGORIES in tools/template.html, rebuild, put the site live, "
              "then run this.")
        return
    if not fresh:
        print("\nEverything in the collection has already been announced. "
              "Nothing to send.")
        return

    subject, body = compose(fresh)
    print("\n  Subject: %s" % subject)
    for w in fresh:
        print("    · %s — %s" % (w["title"], w["medium"]))

    key = os.environ.get("RESEND_API_KEY", "")
    seg = os.environ.get("RESEND_SEGMENT_ID") or os.environ.get("RESEND_AUDIENCE_ID") or ""
    sender = os.environ.get("RESEND_FROM", "")

    if not send:
        print("\nNothing was sent. To send it for real:\n"
              "    python3 tools/notify.py --send")
        return

    missing = [n for n, v in (("RESEND_API_KEY", key),
                              ("RESEND_SEGMENT_ID", seg),
                              ("RESEND_FROM", sender)) if not v]
    if missing:
        sys.exit("\nERROR: not set in the environment: %s\n"
                 "See README.md for where these come from." % ", ".join(missing))

    print("\nThis sends one email to everyone in Resend segment %s." % seg)
    if input('Type SEND to go ahead: ').strip() != "SEND":
        print("Nothing sent.")
        return

    status, text = post("/broadcasts", key, {
        "name": subject,
        "segment_id": seg,       # Resend renamed Audiences to Segments
        "audience_id": seg,      # still accepted, for an older account
        "from": sender,
        "subject": subject,
        "html": body,
        "send": True             # create and send in the one request
    })

    if status not in (200, 201):
        sys.exit("\nERROR: Resend refused it (%s).\n%s\n"
                 "Nothing was recorded, so you can fix it and run this again."
                 % (status, text[:600]))

    record(done + [w["slug"] for w in fresh])
    print("\nSent. %d painting(s) announced, and recorded in "
          "tools/notified.json so they are not announced again." % len(fresh))


if __name__ == "__main__":
    main()
