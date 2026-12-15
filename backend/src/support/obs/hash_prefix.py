"""Print the diagnostic's prefix for an address you type (M9 plan, Task 3; D23).

For the owner, in their own terminal: `uv run python -m support.obs.hash_prefix`. The key
is read without echo and never stored or printed; the address you type isn't printed back
either, so the output can be pasted into a chat without revealing it. Prefixes come out in
the order the addresses were typed: `raw=` matches the diagnostic's `cf` and `xff` fields,
`key=` its `chosen` field (an IPv6 address counts as its /64; D24).
"""

import getpass

from support.api.address import cap_key
from support.obs.diagnostic import prefix


def main() -> int:
    key = getpass.getpass("IP_HASH_KEY (input hidden): ")
    count = 0
    while address := input("Address (blank to finish): ").strip():
        count += 1
        raw = prefix(address, key)
        print(f"address {count}: raw={raw} key={prefix(cap_key(address) or address, key)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
