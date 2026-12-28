# Local network position enrichment (v1.4.4 Alpha 4)

This optional feature correlates an already locally received, decoder-accepted
Mode-S ICAO address with a recent position from a peer receiver, the configured
feeder aircraft.json, or a network API. Nothing is transmitted onward as a
received RF message. The original Beast stream, single-clock MLAT stream,
measured range/coverage, gain studies, and receiver election remain independent.

## Enable

1. Open Capture & forecast as administrator. Enter the feeder aircraft.json URL
   in the existing feeder field if available. Leave it blank otherwise.
2. Enable the desired sources in Network position lookup. Set a daily request
   budget and save capture, network & power settings. No decoder restart needed.
3. Observe the provider status and the Aircraft comparison table's correlated
   ranges and sources. No eligible locally heard aircraft means no API request.
   A lower-priority provider may stay idle if a higher-priority provider matches
   every missing position. Correlated ranges are not independent RF fixes.
4. Historical CSV includes each provider's request count, fresh position count,
   lifetime-of-process matches and per-receiver count, P95 and max correlated range.
   Prior history has blank fields. Counters are not per-aircraft archives.

| Source / priority | Access | Default local limit |
| --- | --- | ---: |
| [adsb.fi](https://github.com/adsbfi/opendata) | Public, keyless; official limit 1 request/sec | 5760/day |
| [adsb.lol](https://www.adsb.lol/docs/open-data/api) | 500/day keyless per IP; eligible free feeder key 7200/day, 2 GB/day; other free tiers lower | 500/day |
| [Airplanes.live](https://airplanes.live/api-plans/) | Eligible feeder IP or an existing API plan/key; subject to provider access | 500/day |

All disabled by default. The app requests at most one batch per origin per
enrichment cycle, with a minimum of 15 seconds between requests and daily budget
pacing. adsb.fi and Airplanes.live use address batches of up to 32; adsb.lol uses
single-address lookups. Provider rate limits can change. The local budget is not
an entitlement and cannot account for other software sharing the same public IP
or key. For adsb.lol the keyless limit is clamped to 500/day, even if configured
higher. For keyed requests set your actual entitlement yourself; the program
does not detect key tier or buy any plan. Do not enable paid overages.

HTTP 401/403, 429 (Retry-After), invalid responses and network errors back off.
The private data-directory budget ledger persists request reservations and
cooldowns across restarts (UTC day boundary); corrupt/unwritable ledger blocks
lookups until repaired. No provider credential is included in the ledger.

## Optional credentials

The default modes require only public or feeder-IP access, if authorized. For
adsb.lol and Airplanes.live, an existing key can be provided through the process's
environment as DUALSKY_ADSBLOL_API_KEY or DUALSKY_AIRPLANES_API_KEY. Keys are never
accepted in URLs or regular settings, returned by the WebUI, or stored by DualSky.
Use the environment of the actual manager process (not a different user shell if
running the Windows service). Restart the manager after provisioning a key.
Avoid putting secrets into shell history, public config files or logs. See
provider documentation for obtaining keys; DualSky does not provision accounts.
There is no key-management UI in this prototype.

## Privacy and provenance

Only six-digit ICAO addresses with two or more recent decoder-accepted messages
and no fresh locally correlated position will be requested. Never candidate-only
addresses, coordinates, receiver samples, timing, or local RSSI. Returned
positions must match requested addresses, specify a current server time and
position age, and meet the existing correlation distance and age limits.

Network RSSI, network message counts and network timing are not adopted.
Only fresh matched positions and limited aircraft registry fields can be used
locally. Source labels distinguish provider ADS-B, provider MLAT and other
provider positions. These are estimates based on the position's age, not proof
that an incomplete message was received at precisely that distance.

Provider attribution and link are shown in the UI and sources are labelled in
aircraft CSV. Use sources under their respective terms; adsb.fi is personal
non-commercial only, adsb.lol is ODbL 1.0, and Airplanes.live access is subject
to its plan/terms. Do not redistribute external positions or metadata to ADS-B
networks. Public SkyEye/multi-node redistribution is not implemented here.


## Experimental network-assisted candidate validation (shadow only)

Enable Network-assisted AP / one-bit candidate research under the provider
settings. The native DualSky1090 decoder must be running with rejected
candidates and, for one-bit hypotheses, sampled soft bits enabled in
Cooperation settings on its next restart. In Cooperative RF → Candidate
research, view fresh network shadow hints, AP plausibility candidates, unique
one-bit shadow hypotheses and ambiguous hypotheses separately by RX.

For full address-parity (AP) candidates, compare the parity-derived address
against the short-lived set of already locally heard, externally matched
ICAOs. If the original address does not match, test only the four weakest
non-header bits (absolute native confidence <= 12) using precomputed parity
syndromes. A unique match is a research hypothesis; ambiguous cases are counted
separately. Sampled phase trials can inflate counts. No message bytes are
repaired, accepted, injected, or passed to the decoder's native peer cache.
No new lookup is triggered by rejected candidates. Network feedback may
include our own receiver, so an API match is not independent CRC evidence.
These counters are diagnostic, not a gain in verified reception or range.
