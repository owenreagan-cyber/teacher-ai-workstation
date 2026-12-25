# Reading web pages on approved sites (web.fetch)

Chief can read one web page at a time, but only on a website you approved. Approval is one site at
a time, you can take it back whenever you like, and Chief never follows links on its own.

## Use it

1. Ask: `read https://espn.com/scores`
2. If the site is new, Chief says so and contacts nothing. Approve it once:
   `cos sites approve espn.com`
3. Ask again. Chief shows the page title and the start of the page, and says which site it read.

`cos sites list` shows what is approved. `cos sites revoke espn.com` removes a site.

## In the app

When you type `read <address>` on a new site, the chat shows a card: "Let me read pages on espn.com?"
with an **Approve** button. Clicking it opens a native Mac dialog from the app itself ("Let Chief
read pages on espn.com?", buttons **Not now** and **Allow**, with Not now as the default). Nothing is
saved until you click Allow there; a web page, the chat window and the floating pill cannot click it.
**Settings > Websites Chief can read** lists every approved site with a **Remove** button.

## What an approval covers

- Only the exact name you typed: `espn.com` and `www.espn.com` are two approvals. If a site sends you
  to its `www` name, Chief tells you which name to approve.
- Reading only: https, the normal port, no login, no cookies, no forms.
- Never a numbers-only address, `localhost`, or a name that points at a private address on your
  network (checked every time, against the address actually used).
- Text pages up to 1 MB, within 15 seconds, at most 60 pages a day.
- Links inside a page are not followed, and a page cannot send Chief to another site.

## What stays fixed

The built-in list of places Chief may reach (`cos/egress.py`) did not change. This is a separate,
narrower door that only opens for sites in `approved_sites.json` in the state folder, which only you
can change. If that file is damaged, no site is approved.

## Not built yet

- A written summary of the page by the local model (today it shows the title and start of the page).
- Reading a search result by number.

Not verified: a real read of a real website (the sandbox has no internet name lookup), so the
live certificate and name-lookup path has only been tested with stand-ins.
