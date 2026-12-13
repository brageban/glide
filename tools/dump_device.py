"""Read-only dump of a Logitech mouse: HID++ feature list, onboard-memory description and raw profile sectors.
Writes nothing to the mouse. Close Glide first. Usage: python tools/dump_device.py > dump.txt"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from glide.logitech import hidpp, onboard  # noqa: E402


def hexdump(b: bytes) -> str:
    return "\n".join(f"  {i:04x}  {b[i:i + 16].hex(' ')}" for i in range(0, len(b), 16))


def main():
    for rx in hidpp.find_receivers():
        for slot in (range(1, 7) if rx.is_receiver else [0xFF]):
            d = hidpp.Device(rx, slot)
            if not d.ping():
                continue
            print(f"== {rx.product} {rx.pid:04X} slot {slot}: {d.name()}")
            print("features:", " ".join(f"{f:04X}" for f in d.all_features()))
            if not d.has(hidpp.ONBOARD_PROFILES):
                print("no onboard profiles")
                continue
            desc = onboard.description(d)
            print("description:", desc.__dict__)
            entries, rom = onboard.read_directory(d, desc)
            print("directory:", [(hex(e.sector), e.enabled) for e in entries], "from ROM" if rom else "user")
            print("active sector:", hex(int.from_bytes(d.call(hidpp.ONBOARD_PROFILES, 4)[0:2], "big")))
            for e in entries[:2]:
                raw = onboard.read_sector(d, e.sector, desc.sector_size)
                print(f"sector {e.sector:#06x} crc_ok={onboard.crc_ok(raw)} size={len(raw)}")
                print(hexdump(raw))


main()
