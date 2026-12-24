# Commute (drive time and "leave by")

Chief can show your drive time with current traffic, from **Apple Maps** or **Google Maps**. You pick
one; it is **off** until you do. Home to work in the morning, work to home in the afternoon.

What it sends: two coordinates, rounded to about 100 m. No names, no addresses. It only looks things up
on weekdays, 5:00 to 9:30 and 14:00 to 18:30, and keeps each answer for 10 minutes.

Defaults: from `home` (Sims, NC) to `work` (Clayton, NC). Both come from `places` in your settings.

## Option A: Apple Maps (free, no key)

Run these on your Mac, one at a time:

```
cd ~/Projects/taw-canvas-announcements
scripts/cos-build-maps-helper.sh
```

Check it with one real lookup (it should print one line starting with `{"distance_m"` and `"ok":true`):

```
cos/helpers/maps-eta/build/chief-maps-eta --from 35.76,-78.06 --to 35.65,-78.46
```

Then turn it on:

```
bin/cos config set commute_provider '"apple"'
```

## Option B: Google Maps (needs a key, billed by Google)

1. In Google Cloud Console, create a project, enable **Routes API**, and create an API key. Restrict the
   key to the Routes API.
2. Store it in the Keychain. This prompts you for the key; type or paste it there (it is not shown):

```
security add-generic-password -s chief-maps-google -a chief -w
```

3. Turn it on:

```
cd ~/Projects/taw-canvas-announcements
bin/cos config set commute_provider '"google"'
```

Cost control: Chief counts its Google requests and stops at **40 a day** (about 800 a month on school
days). Change it with `bin/cos config set commute_daily_limit 20`. Check Google's current free allowance
and prices in your Cloud Console before relying on it.

## Leave-by time

To see "Leave by 7:05 AM", set when you need to arrive (24-hour clock):

```
bin/cos config set commute_arrive_by '"07:30"'
```

Switch sources any time with `commute_provider` set to `"apple"`, `"google"` or `"off"`.

## Not verified yet

The Apple Maps helper and a real Google Maps request have not been run on a real Mac. The tests use
stand-ins for both. First real run: do the check in Option A or B and tell Chief what you see.
