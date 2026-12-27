"""Check one offline USB capture, without opening a device or echoing input."""
import sys

seen = 0
for line in sys.stdin.buffer:
    marker = line.rstrip(b"\r\n")
    if seen and marker.lstrip().startswith((b"ROM boot", b"ESP-ROM:", b"rst:0x")):
        sys.exit(f"reset banner after marker {seen}; use a single boot")
    if not marker.startswith(b"BLUECHECK"):
        continue
    expected = b"BLUECHECK BLOOD C6 160 " + (b"B" if seen % 2 else b"A")
    if seen >= 12 or marker != expected:
        sys.exit(f"unexpected marker at position {seen + 1}")
    seen += 1

if seen != 12:
    sys.exit(f"incomplete capture: {seen} of 12 markers")
print("12/12 alternating markers; reported clock 160 MHz")
