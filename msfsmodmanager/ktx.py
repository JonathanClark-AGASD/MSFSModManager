"""Rewrap BCn DDS textures as MSFS 2024 (Asobo-style) KTX2 files without re-encoding.

The block-compressed payload of a DDS (BC1/BC3/BC4/BC5/BC7) is the same data a KTX2
holds; only the container differs. Each output copies its Data Format Descriptor and
ASOBO_* key/values from a reference KTX2 (the base aircraft's same-named texture) so the
sim treats it like the original. Proven in MSFS 2024 with the Fly the Maddog X.
"""
import os
import shutil
import struct

KTX_ID = b"\xabKTX 20\xbb\r\n\x1a\n"
DXGI_TO_VK = {71: 133, 72: 133, 77: 137, 78: 137, 80: 139, 81: 140,
              83: 141, 84: 142, 98: 145, 99: 145}
FOURCC_TO_VK = {b"DXT1": 133, b"DXT5": 137, b"ATI2": 141, b"BC5U": 141,
                b"BC5S": 142, b"ATI1": 139, b"BC4U": 139, b"BC4S": 140}
BLOCK_BYTES = {133: 8, 139: 8, 140: 8, 137: 16, 141: 16, 142: 16, 145: 16}


class TextureError(Exception):
    pass


def read_ktx_header(path):
    with open(path, "rb") as fh:
        k = fh.read(8192)
    if k[:12] != KTX_ID:
        raise TextureError(f"not a KTX2 file: {path}")
    vk = struct.unpack_from("<I", k, 12)[0]
    dfdo, dfdl, kvdo, kvdl = struct.unpack_from("<4I", k, 48)
    return vk, k[dfdo:dfdo + dfdl], k[kvdo:kvdo + kvdl]


def collect_donor_dfds(texture_dir):
    """vkFormat -> DFD bytes, taken from any KTX2 in the base aircraft."""
    out = {}
    for f in sorted(os.listdir(texture_dir)):
        if f.upper().endswith(".KTX2"):
            try:
                vk, dfd, _ = read_ktx_header(os.path.join(texture_dir, f))
            except (TextureError, OSError):
                continue
            out.setdefault(vk, dfd)
    return out


def dds_info(path):
    with open(path, "rb") as fh:
        d = fh.read(148)
    if d[:4] != b"DDS ":
        raise TextureError(f"not a DDS file: {os.path.basename(path)}")
    h, w = struct.unpack_from("<II", d, 12)
    mips = max(1, struct.unpack_from("<I", d, 28)[0])
    fourcc = d[84:88]
    if fourcc == b"DX10":
        dxgi = struct.unpack_from("<I", d, 128)[0]
        if dxgi not in DXGI_TO_VK:
            raise TextureError(f"unsupported DXGI format {dxgi}: {os.path.basename(path)}")
        return w, h, mips, DXGI_TO_VK[dxgi], 148
    if fourcc not in FOURCC_TO_VK:
        raise TextureError(f"unsupported DDS format {fourcc!r}: {os.path.basename(path)}")
    return w, h, mips, FOURCC_TO_VK[fourcc], 128


def dds_to_ktx2(src, ref, dst, donor_dfds):
    """Convert src DDS to dst KTX2 using ref KTX2's descriptor/metadata. Returns (vk, w, h, mips)."""
    w, h, mips, vk, off = dds_info(src)
    rvk, dfd, kvd = read_ktx_header(ref)
    if rvk != vk:
        if vk not in donor_dfds:
            raise TextureError(f"no reference descriptor for format {vk}: {os.path.basename(src)}")
        dfd = donor_dfds[vk]
    bb = BLOCK_BYTES[vk]
    with open(src, "rb") as fh:
        data = fh.read()
    levels, p = [], off
    for i in range(mips):
        n = max(1, ((w >> i) + 3) // 4) * max(1, ((h >> i) + 3) // 4) * bb
        levels.append(data[p:p + n])
        p += n
    if p > len(data):
        # header promises more mip levels than the file holds: keep the complete ones
        full = []
        p = off
        for lv in levels:
            if len(lv) and p + len(lv) <= len(data):
                full.append(lv)
                p += len(lv)
            else:
                break
        if not full:
            raise TextureError(f"truncated texture: {os.path.basename(src)}")
        levels, mips = full, len(full)

    dfd_off = 80 + 24 * mips
    kvd_off = dfd_off + len(dfd)
    cur = kvd_off + len(kvd)
    offsets, body = [0] * mips, bytearray()
    for i in reversed(range(mips)):  # KTX2 stores the smallest level first
        pad = (-cur) % bb
        body += b"\0" * pad
        cur += pad
        offsets[i] = cur
        body += levels[i]
        cur += len(levels[i])
    out = bytearray(KTX_ID)
    out += struct.pack("<9I", vk, 1, w, h, 0, 0, 1, mips, 0)
    out += struct.pack("<4I2Q", dfd_off, len(dfd), kvd_off, len(kvd), 0, 0)
    for i in range(mips):
        out += struct.pack("<3Q", offsets[i], len(levels[i]), len(levels[i]))
    out += dfd + kvd + body
    with open(dst, "wb") as fh:
        fh.write(out)
    if os.path.exists(ref + ".json"):
        shutil.copy(ref + ".json", dst + ".json")
    return vk, w, h, mips
