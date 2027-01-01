# NetView OSS — release candidate

A local, read-only monitoring dashboard for MikroTik RouterOS devices, derived from the useful resource and interface-counter logic in an existing internal NetView tool. This separate candidate does not contain any live network configuration or historical data.

## Quick start (demo, Python 3.10+)

Run:

    python netview.py

Open http://127.0.0.1:8766 in your browser. Demo mode uses **synthetic data**. No routers are contacted.

## Live monitoring

Install the optional dependency:

    python -m pip install -r requirements.txt

Copy config.example.json to config.local.json outside the repository or keep it untracked. Set authorized device names, addresses, a dedicated read-only RouterOS SSH username, private-key **path**, and a known_hosts file containing independently verified router host keys. Set the interface to monitor. Do not store key material, tokens, or credentials in the repository.

    python netview.py --config config.local.json

NetView queries CPU, RAM, uptime, model, version, and interface counters. The dashboard displays receive/transmit rates when two valid samples are available, labels stale data, and keeps the most recent 180 samples in memory. No router configuration is changed. New or mismatched SSH host keys are rejected; unsupported legacy SSH configurations may fail. Do not weaken your SSH configuration merely to use this tool.

The dashboard listens on loopback only; it is not designed to be exposed publicly. Any local user able to connect to the port can see the configured display names and measurements. Use a trusted workstation.

## Tests

    python -B -m unittest discover -s tests -v

The tests use fake RouterOS output, not production devices. Live interoperability has not yet been verified for this separate candidate. Historical database persistence, VPN reachability and security log monitoring from the internal edition are intentionally out of scope for this first candidate release.

## License and release status

MIT licensed (see LICENSE). This is the first public release candidate. No claim of public adoption is made.
