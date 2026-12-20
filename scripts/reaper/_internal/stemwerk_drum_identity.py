"""Linux DrumSep v2 filesystem stamps and receipt-binding helpers."""
import hashlib
import json
import os
import stat
import struct


class UnsupportedFilesystemError(ValueError):
    """Raised when a Linux filesystem does not provide a supported stable identity ioctl."""


def object_id(fd):
    """Linux x86_64 UAPI. Ask about this fd, including btrfs subvolume on nested mounts."""
    import fcntl
    try:
        # BTRFS_IOC_FS_INFO / GET_SUBVOL_INFO (linux/btrfs.h).
        fs = bytearray(1024)
        fcntl.ioctl(fd, 0x8400941F, fs)
    except OSError as exc:
        import errno
        if exc.errno != errno.ENOTTY:
            raise ValueError("filesystem_identity_unavailable") from exc
        fs = bytearray(17)
        try:
            kind = bytearray(129)
            fcntl.ioctl(fd, 0x80811501, kind)  # FS_IOC_GETFSSYSFSPATH
        except OSError as err:
            if err.errno == errno.ENOTTY:
                raise UnsupportedFilesystemError("filesystem_identity_unavailable") from err
            raise ValueError("filesystem_identity_unavailable") from err
        sysfs_path = bytes(kind[1:1 + kind[0]])
        if not sysfs_path.startswith(b"ext4/"):
            if kind[0] > 0 and b"/" in sysfs_path:
                raise UnsupportedFilesystemError("filesystem_identity_unavailable")
            raise ValueError("filesystem_identity_unavailable")
        try:
            fcntl.ioctl(fd, 0x80111500, fs)  # FS_IOC_GETFSUUID
        except OSError as err:
            raise ValueError("filesystem_identity_unavailable") from err
        if fs[0] != 16 or not any(fs[1:]):
            raise ValueError("filesystem_identity_unavailable")
        return ["ext4", fs[1:].hex()]
    info = bytearray(504)
    fcntl.ioctl(fd, 0x81F8943C, info)
    subvolume = struct.unpack_from("=Q", info)[0]
    if not any(fs[16:32]) or not subvolume or (subvolume != 5 and not any(info[296:312])):
        raise ValueError("filesystem_identity_unavailable")
    return ["btrfs", fs[16:32].hex(), subvolume, info[296:312].hex()]


def stamp(path):
    resolved = path.resolve(strict=True)
    fd = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            raise ValueError("unsafe_runtime_path")
        volume = object_id(fd)
        if not os.path.samestat(st, path.stat()) or path.resolve(strict=True) != resolved:
            raise ValueError("runtime_changed")
        return (str(path), str(resolved), volume, st.st_ino, st.st_mode, st.st_size,
                st.st_mtime_ns, st.st_ctime_ns)
    finally:
        os.close(fd)


def bind_receipt(identity, source, backend, mode):
    if not identity:
        raise ValueError("runtime_identity_unavailable")
    data = ["linux-drumsep-v2", identity, source, backend, mode]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


# Reviewed replacement for the cebf23bb CUDA legacy verification source.
MIGRATION_SETUP_SHA256 = "4e9f089bb12fe56898662367c549af705beeb84264ef2f45f0b7c8671f4e3d7b"
