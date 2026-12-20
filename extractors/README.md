# extractors

This directory contains the per-vendor extractor scripts and their manifests.

Each extractor is a small, standalone program that turns one incoming
RFC822 email into zero or more structured artifacts. The Rust pipeline
(`src/extractor.rs`, `src/artifacts.rs`) discovers extractors at startup
by scanning this directory for `*.yaml` manifests; the rest of the
contract - stdin, cwd, artifact filenames - is documented here.

Files whose names begin with `.` or `_` are skipped during discovery,
so the `_lib/` and `_tests/` directories are invisible to the loader
and free to hold whatever helpers and fixtures are convenient.

## Manifest YAML format

A manifest is named `<extractor-stem>.yaml`. By default it pairs with
a sibling executable script at `<extractor-stem>.py`; the `script:`
field overrides that when the script lives elsewhere or under a
different name.

```yaml
name: my-vendor              # required: unique identifier
order: 50                    # optional: lower runs earlier; default 100
script: my-vendor.py         # optional: defaults to <stem>.py next to the manifest
from_domains:                # optional: dispatch hint, case-insensitive
  - vendor.example
  - "*.vendor.example"       # wildcard matches the bare domain and any subdomain
subject_regex: "(?i)..."     # optional: dispatch hint, full Rust regex syntax
requires:                    # optional: body-shape requirements (all must hold)
  - html                     #   message has a text/html part
  - text                     #   message has a text/plain part
  - "attachment:text/calendar"            # has a part of this MIME type
  - "attachment:filename:*.ics"           # has a part whose filename matches
require_dkim:                # optional: only run if Authentication-Results
  - vendor.example           #   shows a passing DKIM signature from one of
  - ".vendor.example"        #   these domains (leading `.` = suffix match,
                             #   matches subdomains only, not the bare domain)
unsigned_before: "2019-01-01" # optional: also accept unsigned mail received
                             #   before this date (needs require_dkim)
```

### Fields

| Field            | Type            | Required | Notes |
|------------------|-----------------|----------|-------|
| `name`           | string          | yes      | Unique across all discovered manifests. Used in logs and `seen.db`. |
| `order`          | int             | no       | Default `100`. Lower numbers run earlier; ties break on manifest filename. The generic schema.org extractor is `10`, ICS passthrough is `20`, vendor extractors are `50`. |
| `script`         | string          | no       | Path to the executable, relative to the manifest's directory. Defaults to `<manifest-stem>.py`. Must be `chmod +x`. |
| `from_domains`   | list of strings | no       | Case-insensitive match against the lowercased `From:` domain. `*.example.com` matches `example.com` and any subdomain. Empty list means "no `From:` constraint". |
| `subject_regex`  | string          | no       | A regex (compiled with the Rust `regex` crate) applied to the `Subject:` header. Use `(?i)` for case-insensitive matching. |
| `requires`       | list of strings | no       | Each entry must be satisfied. Supported shapes: `html`, `text`, `attachment:<type>/<subtype>`, `attachment:filename:<pattern>`. Filename patterns accept a single leading or trailing `*` (e.g. `*.ics`, `boarding-*`). |
| `require_dkim`   | list of strings | no       | DKIM signing domains that authorise the message. Plain entries are exact matches; entries with a leading `.` are suffix matches against the signing domain (`.myshopify.com` matches `shop42.myshopify.com` but not `myshopify.com`). |
| `unsigned_before` | `YYYY-MM-DD`   | no       | When the vendor started signing (midnight UTC). Mail that fails `require_dkim` still runs if it was received before this date. Requires `require_dkim`. |

### Dispatch semantics

All four hint categories (`from_domains`, `subject_regex`, `requires`,
`require_dkim`) act as cheap prefilters. Within one category, *at least
one* entry must match (or none for `requires`, where *every* entry
must match). Across categories, *all* declared categories must match.
An omitted or empty category means "no constraint".

`from_domains`, `subject_regex` and `requires` are evaluated against
parsed headers and (for `requires`) the IMAP `BODYSTRUCTURE` summary,
so they can skip whole classes of messages before the extractor
process is spawned. `require_dkim` consults the topmost
`Authentication-Results` header; messages that lack the header
entirely are skipped (the milter front-end, which sees mail before the
MTA authenticates it, explicitly opts out at run time).

`unsigned_before` is for vendors that only started signing at some
point, so their older mail has no signature to check. Whether a
message predates the cutoff is decided by when it reached the mailbox
(IMAP INTERNALDATE, the Maildir delivery timestamp, or `replay
--received-at`), never by its `Date:` header, which a forger writes.
Don't check the `Date:` header in the script for this purpose either;
it protects nothing.

Validate manifests with `cargo run -- lint` - it parses every YAML,
checks for missing or non-executable scripts, bad regexes, unknown
`requires` shapes, and duplicate `name:` fields.

## What an extractor must do

The Rust pipeline invokes an extractor as a subprocess. The full
input/output contract is:

- **stdin**: the raw RFC822 message, unmodified.
- **cwd**: a fresh, empty per-extractor tempdir. The script may write
  whatever it likes into cwd; the pipeline reads it back when the
  process exits.
- **stdout / stderr**: captured to logs. **Not used** for artifact
  discovery - write files, not JSON.
- **exit code**: `0` for success (an empty cwd is fine and means
  "nothing to extract"); non-zero means "this extractor failed", which
  is logged at WARN and does not affect any other extractor.
- **timeout**: per-extractor, default 10s. Killed on timeout.

A typical Python extractor opens like:

```python
#!/usr/bin/env python3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "_lib"))
from mailsift_extractor import read_message

mail = read_message()  # parses sys.stdin

mail.from_address  # "noreply@vendor.example"
mail.subject, mail.date  # parsed for you
mail.text, mail.html  # decoded bodies, or None
mail.ld_json  # parsed application/ld+json blocks
mail.attachments  # [Attachment(filename, mime_type, bytes, ...)]

Path("flight-fr1234.event.ics").write_bytes(cal.to_ical())
```

The `mailsift_extractor` helper is a convenience for Python extractors.
Scripts in other languages are equally welcome; they just have to parse
the RFC822 themselves.

### Artifact filenames

The pipeline classifies every file in cwd by its suffix:

| Suffix                  | Kind           | Required content                                                                                       |
|-------------------------|----------------|--------------------------------------------------------------------------------------------------------|
| `<slug>.event.ics`      | `event`        | A valid iCalendar file. `UID` inside is the dedup key. Multiple `VEVENT`s in one file are split.       |
| `<slug>.reservation.json` | `reservation` | A schema.org-style reservation object (`FlightReservation`, `TrainReservation`, `LodgingReservation`, `EventReservation`, `FoodEstablishmentReservation`, `BusReservation`). The Rust side converts it to a calendar event. |
| `<slug>.parcel.json`    | `parcel`       | Loose schema.org `ParcelDelivery` JSON. Must include `trackingNumber` (the dedup key). Merged with any prior file for the same tracking number. |
| `<slug>.receipt.json`   | `receipt`      | Loose schema.org `Order` / `Invoice` JSON. Must include `orderNumber` (or `identifier`) and a merchant/seller name. |
| `<slug>.receipt.<ext>`  | `receipt-file` | Preserved receipt attachment (typically the original PDF). Any extension other than `json` triggers this kind. Requires a sibling `<slug>.receipt.json` in the same run; the two files are filed next to each other on disk. |
| `<slug>.bill.json`      | `bill`         | JSON with `payee`, `amount`, `dueDate`, `invoiceNumber`.                                               |
| `<slug>.bill.<ext>`     | `bill-file`    | Preserved bill attachment (typically the original PDF). Any extension other than `json` triggers this kind. Requires a sibling `<slug>.bill.json` in the same run; the two files are filed next to each other on disk. |
| `<slug>.subscription.json` | `subscription` | Schema.org-ish JSON carrying at minimum `subscriptionDuration`. Downstream tooling synthesises renewal reminders from it. |
| `<slug>.ticket.<ext>`   | `ticket`       | Any binary blob (PDF, pkpass, image, ...). Dedup is by content hash; `<ext>` is taken literally as the on-disk extension. |

The `<slug>` part is the extractor's choice and becomes the default
filename when filed on disk. Dotfiles and `_*` files (notably the
optional `_manifest.json`) are skipped silently; any other unrecognised
filename in cwd is logged at WARN.

Bills, parcels and subscriptions are **not** auto-synthesised into
calendar events. If you want the bill due date on the calendar, emit
both a `.bill.json` *and* a `.event.ics` from the same extractor -
explicit beats clever.

### Timestamps

Mail gives times as wall-clock times somewhere: at the departure
airport, at the hotel, at your front door. An artifact should say
where, by carrying the UTC offset (`2024-07-16T08:45:00+02:00`). The
pipeline turns such a time into the right instant; a time without an
offset (`2024-07-16T08:45:00`) is filed as floating and shows up at
that wall-clock time wherever the calendar is read, which is wrong as
soon as you look at it from another timezone.

So an extractor that emits a time is expected to work out the offset:

- from the place the mail states. `_lib/timezones.py` has lookups for
  airports (by IATA code or name), towns, countries and postal
  addresses, and `localize()` to apply the result. A flight departs in the departure
  airport's zone and arrives in the arrival airport's;
- from the vendor, when it only operates in one zone (a national
  parcel carrier, a domestic train operator);
- from the mail itself, when it prints an offset or zone next to the
  time.

When none of those settles it, emit the time without an offset. Don't
guess: a floating time is right for whoever is in the same place as
the event, while a wrong offset is wrong for everybody. The lookups
return every zone a place could be in and `localize()` only attaches
an offset when they agree, so an ambiguous name ("Springfield") comes
out floating without the extractor having to notice.

```python
from datetime import datetime
from timezones import airport_zones, localize

departure = datetime(2024, 7, 16, 8, 45)
localize(departure, airport_zones("AMS")).isoformat()
# '2024-07-16T08:45:00+02:00'
localize(departure, airport_zones(name="Springfield")).isoformat()
# '2024-07-16T08:45:00'
```

Railway stations are looked up by name with `station_zones()` from
`_lib/stations.py`. It reads Trainline's
[stations dataset](https://github.com/trainline-eu/stations), which is
a git submodule in `_lib/trainline-stations`; update the submodule to
pick up new stations.

Do date arithmetic (an arrival after midnight, the year a boarding
pass leaves off) on the naive values and localize last, and keep slugs
and identifiers derived from the naive time so they stay stable. Dates
without a time need no zone.

The lookups take their data from the `airportsdata` and
`geonamescache` packages and from the system's tzdata, rather than
from tables kept here. Prefer extending them over listing places in an
extractor.

### Outgoing parcels

A `.parcel.json` describes a parcel coming to you unless it carries
`"mailsift:direction": "outgoing"`, for parcels you are sending: a
postage label you bought, a drop-off or collection receipt. schema.org
has no property for which way a parcel is going, hence the namespaced
field; leave it out for incoming parcels rather than writing
`"incoming"`. For an outgoing parcel, `merchant` stays unset (you are
the sender) and the recipient goes in `deliveryAddress`, a
`PostalAddress` whose `name` is who it is addressed to:

```json
{
  "@context": "https://schema.org",
  "@type": "ParcelDelivery",
  "trackingNumber": "1Z0000000000000004",
  "provider": {"@type": "Organization", "@id": "ups", "name": "UPS"},
  "deliveryStatus": "Scheduled",
  "mailsift:direction": "outgoing",
  "deliveryAddress": {"@type": "PostalAddress", "name": "Example Returns Centre"}
}
```

Once a record is marked outgoing, later mails about the same tracking
number keep the marker, since parcels merge by overlaying fields.

### Optional `_manifest.json`

An extractor may drop a `_manifest.json` in cwd with `notes` and
per-file `annotations`. It is purely informational: the pipeline still
discovers artifacts by scanning cwd, and the manifest can neither add
nor remove them.

```jsonc
{
  "notes": ["matched ld+json FlightReservation for FR1234"],
  "annotations": {
    "flight-fr1234.reservation.json": { "confidence": "high", "source": "ld+json" }
  }
}
```

### Dedup is the Rust side's job

Extractors do not deal with `seen.db`, CalDAV, the on-disk layout, or
duplicate detection. They just need to produce stable identifiers
*inside* the artifacts (the `UID` in an `.ics`, `trackingNumber` in a
parcel, `orderNumber` in a receipt, `invoiceNumber` in a bill); the
Rust side derives the dedup key from there.

### Debugging

Because the contract is "stdin in, files out", running an extractor
by hand is one line:

```sh
mkdir /tmp/run && cd /tmp/run && cat saved-message.eml | /path/to/extractors/my-vendor.py
ls
```

Each `_tests/test_<extractor>.py` exercises the script the same way
against canned messages.

