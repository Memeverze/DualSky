# Adaptive MLAT integration — DualSky

For the 1.4.0 prototype and the existing ADSB.im native-container setup, see **MLAT-PROTOTYPE.md**. Do not deploy a duplicate sidecar if your current native MLAT clients and PiAware already use TCP 30035.

## Architecture

| Port | Purpose |
|---:|---|
| 30005 | Combined strongest-duplicate ADS-B diversity stream, retained by ADSB.im |
| 30015 | Original RX1 Beast |
| 30025 | Original RX2 Beast |
| **30035** | **Elected single-clock Mode-S MLAT stream** |

Do not send the combined 30005 source to an MLAT client. The two dongles have independent hardware sample clocks. Choosing the strongest individual decoded copy of a Mode-S message is useful for ADS-B forwarding, but interleaving two unsynchronized timestamps corrupts MLAT. On 30035 DualSky sends only one eligible receiver's exact unmodified timestamp, amplitude, and Mode-S payload, excluding zero and synthetic MLAT timestamps. A large backward hardware timestamp jump also closes the client streams; ordinary 48-bit wraparound and small reordering are not treated as new clocks.

The selector compares matching identical Mode-S payloads (45 ms host-arrival matching, not RF time-of-arrival), signed median amplitude difference, fraction of stronger matches, Mode-S arrival rate, health, and observation duration. Signal amplitudes are approximate comparative decoder measurements, not calibrated RF levels. Identical payloads within the window are not proof of the same RF transmission. Default rolling evidence is 120 seconds, at least 60 pairs, 2 dB advantage in at least 60% of matched pairs, and at least 85% of the incumbent's Mode-S rate; switch only after 300 seconds of sustained evidence with a 600-second elective-switch cooldown. Loss of the selected clock or sustained silence with another healthy source allows faster failover. The default auto mode can be pinned or disabled in Capture & forecast.

Each receiver stream has a connection epoch. Every source/epoch change disconnects old MLAT TCP clients before sending anything from the new clock, with a two-second settling hold. Clients must reconnect and the network must resynchronize. Actual network synchronization and coverage are provider-dependent and may take minutes. The original [mutability client coordinator](https://github.com/mutability/mlat-client/blob/master/mlat/client/coordinator.py) reports input disconnects and clock-reset events; provider forks need field validation. Never attempt per-message source selection for MLAT.

The [Ultrafeeder documentation](https://github.com/sdr-enthusiasts/docker-adsb-ultrafeeder#mlat-configuration) supports a separate `input_connect` and `uuid` for each client. [FlightAware's MLAT overview](https://www.flightaware.com/adsb/mlat/) explains geographic receiver separation. The two closely spaced SDRs are one receiver site, not two separate geographically useful MLAT stations.

## Existing ADSB.im feeder VM: separate MLAT-only sidecar

This release includes **generate_mlat_compose.py**, which generates a private Compose configuration from your original ADSB.im .backup. It reads only the original configuration's MLAT destinations, UUIDs, antenna coordinates/altitude, and station name. It creates no new IDs, does not modify ADSB.im, does not expose credentials to console output, and does not start a container.

You can also use the separately supplied private compose file if generated for your own backup. It uses the same station UUIDs; never share or commit it publicly.

1. Upgrade DualSky, keeping your config.json and data. Use its new TCP 30035 MLAT output. Allow TCP 30035 from the feeder VM through the Windows firewall on the trusted network only; preserve TCP 30005. In PowerShell on the Windows node, inspect the MLAT status on the dashboard.
2. On the ADSB.im VM, disable MLAT clients that would reuse these identities. Keep normal ADS-B sharing enabled on 30005. Verify separately that any provider-specific MLAT processes using the merged input (such as PiAware or other commercial feeder clients) are disabled. Disabling the general MLAT toggle may not control every provider-specific client. This sidecar only migrates the original Ultrafeeder MLAT destinations, not proprietary MLAT implementations.
3. Transfer the prepared private compose file to your Linux VM, or transfer the configuration backup and generator, then generate a fresh file locally:

       python3 generate_mlat_compose.py YOUR-ADSBIM.backup --receiver 10.0.0.45 --map-bind 10.0.0.40 --map-port 1091 --output compose.mlat.json

   The IPs are examples for your existing setup: use the Windows SDR node's actual address and the VM's actual private LAN IP. The generated file uses only a specific private bind address (default loopback if omitted); ensure the chosen address and port are free. Check the original antenna coordinates and altitude locally, especially if the antennas moved. Docker bridge networking and outgoing connections to the chosen aggregation servers are required. The generator does not open any remote connection.

4. In the directory containing the private compose file, validate and start a separate project:

       chmod 600 compose.mlat.json
       sudo docker compose -p dualsky-mlat -f compose.mlat.json config -q
       sudo docker compose -p dualsky-mlat -f compose.mlat.json up -d
       sudo docker compose -p dualsky-mlat -f compose.mlat.json ps
       sudo docker compose -p dualsky-mlat -f compose.mlat.json logs -f --tail 80

   Docker may need to download the official Ultrafeeder container image. The generator uses the official latest image tag; pin a tested version if required. There are no outbound ADS-B connectors in the generated sidecar. Its private map reads combined ADS-B, but all MLAT clients connect directly to the elected 30035 source using their original UUIDs.

5. Wait for MLAT synchronization, check peer count, outlier percent and clock reset logs. Ensure the VM has accurate NTP time, correct station coordinates, and reliable network. Elective handoffs intentionally interrupt synchronization. If an aggregator rejects the source or synchronization remains poor, pin one RX for this output and troubleshoot before re-enabling automatic choice. Upstream client and provider behavior cannot be tested from the build environment.

6. The sidecar map is normally available at `http://VM_IP:1091/`. Locate its aircraft JSON endpoint using the map or test `http://VM_IP:1091/data/aircraft.json` and `http://VM_IP:1091/tar1090/data/aircraft.json`; exact URL depends on image routing. Use the verified JSON URL in DualSky → Capture & forecast → Position enrichment. The sidecar's MLATHUB integrates returned results into the local map; do not feed calculated MLAT positions back as raw local Beast data. No need to change existing ADSB.im map or aggregator configuration. Optional integration of returned MLATHUB data into the existing ADSB.im display can be done separately, using MLATHUB's documented result stream only, never its normal ADS-B combined data.

Rollback (does not change or restart the original ADSB.im containers):

       sudo docker compose -p dualsky-mlat -f compose.mlat.json down

Before re-enabling ADSB.im MLAT clients with the same station credentials, ensure the sidecar is stopped. If you want near-continuous MLAT, use Full power or conservative Eco rather than aggressive standby, or pin a single source. Do not enable an individual source lock unless that receiver needs continuous full-power feeding; the elected MLAT output intentionally manages clock changes itself.

## Positionless contacts and aircraft registry

The original 1.2.0 behavior remains: decoded positionless ICAO contacts can be matched against a fresh position from the other SDR or the sidecar's readsb/tar1090 JSON. Stale/missing positions remain unknown. The UI explicitly separates estimated source-correlated range from locally decoded range, and never synthesizes Beast messages. A registry alone identifies an aircraft and cannot locate it.

Run Download-Registry.cmd to optionally import the public [tar1090-db](https://github.com/wiedehopf/tar1090-db) registration/type data, or maintain your own local aircraft_registry.csv. This is separate from the MLAT client UUIDs and does not contact the MLAT network.
