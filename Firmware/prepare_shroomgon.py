# Runs ON THE BADGE (via `mpremote run`) to provision a Shroomgon EEPROM.
# Uses the badge OS's own hexpansion tooling - no hand-rolled header bytes.
#
# Writes the THEX header, formats a LittleFS partition and mounts it at /eeprom.
# Keep this in ONE mpremote session with the app.py copy so the mount stays live:
#   mpremote run prepare_shroomgon.py + fs cp app.py :/eeprom/app.py
#
# >>> EDIT PORT to the slot the Shroomgon is physically plugged into (1-6). <<<
PORT = 2

from machine import I2C
from system.hexpansion.header import HexpansionHeader, write_header
from system.hexpansion.util import (
    detect_eeprom_addr,
    get_hexpansion_block_devices,
    read_hexpansion_header,
)
import vfs

i2c = I2C(PORT)

addr, addr_len = detect_eeprom_addr(i2c)
if addr is None:
    raise RuntimeError("No EEPROM found on port %d - check the slot" % PORT)
print("EEPROM at", hex(addr), "addr_len", addr_len)

# M24C64: 8 KB, 32-byte pages, I2C 0x50.
header = HexpansionHeader(
    manifest_version="2024",
    fs_offset=32,               # filesystem starts after the 32-byte header page
    eeprom_page_size=32,
    eeprom_total_size=8192,     # 8 KB
    vid=0xCA75,
    pid=0x534D,                 # "SM" - Shroomgon
    unique_id=0x0,
    friendly_name="Shroomgon",  # 9 chars, fills the 9s field exactly
)

write_header(PORT, header, addr=addr, addr_len=addr_len,
             page_size=header.eeprom_page_size)

# Read back and validate checksum (from_bytes raises on mismatch).
header = read_hexpansion_header(i2c, addr, set_read_addr=True, addr_len=addr_len)
if header is None:
    raise RuntimeError("Failed to read back header")
print("Header OK:")
print(header)

eep, partition = get_hexpansion_block_devices(i2c, header, addr, addr_len=addr_len)

vfs.VfsLfs2.mkfs(partition)     # format LittleFS

try:
    vfs.umount("/eeprom")
except OSError:
    pass
vfs.mount(partition, "/eeprom")
print("Mounted at /eeprom - ready for: mpremote fs cp app.py :/eeprom/app.py")
