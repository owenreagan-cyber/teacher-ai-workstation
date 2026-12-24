# Reading web pages on approved sites (web.fetch)

Chief can read one web page at a time, but only on a website you approved. Approval is one site at
a time, you can take it back whenever you like, and Chief never follows links on its own.

## Use it

1. Ask: `read https://espn.com/scores`
2. If the site is new, Chief says so and contacts nothing. Approve it once:
   `cos sites approve espn.com`
3. Ask again. Chief shows the page title and the start of the page, and says which site it read.

`cos sites list` shows what is approved. `cos sites revoke espn.com` removes a site.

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

- An approval card in the app instead of the Terminal command (next slice).
- A written summary of the page by the local model (today it shows the title and start of the page).
- Reading a search result by number.

Not verified: a real read of a real website (the sandbox has no internet name lookup), so the
live certificate and name-lookup path has only been tested with stand-ins.
