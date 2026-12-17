#!/usr/bin/python3
"""Align the Linux Lima guest's private group with the VirtioFS host group."""

import errno
import grp
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys


def align_group(uid, gid):
    if os.geteuid() != 0 or uid <= 0 or gid <= 0:
        raise ValueError('VirtioFS group alignment requires guest root and non-root host IDs')

    user = pwd.getpwuid(uid)
    if user.pw_gid == gid:
        return False

    group = grp.getgrgid(user.pw_gid)
    if (group.gr_name != user.pw_name or set(group.gr_mem) - {user.pw_name}
            or any(account.pw_gid == group.gr_gid and account.pw_name != user.pw_name
                   for account in pwd.getpwall())):
        raise ValueError(f'guest group {group.gr_name} is not private to {user.pw_name}')
    try:
        occupied = grp.getgrgid(gid)
    except KeyError:
        pass
    else:
        raise ValueError(f'host GID {gid} is already assigned to guest group {occupied.gr_name}')

    # groupmod updates the primary GID in /etc/passwd without traversing the share.
    subprocess.run(['groupmod', '--gid', str(gid), group.gr_name], check=True, timeout=30)
    if pwd.getpwuid(uid).pw_gid != gid:
        raise ValueError(f'guest user {user.pw_name} still has the wrong primary GID')
    return True


def migrate_docker_group(uid, old_gid, gid):
    user = pwd.getpwuid(uid)
    if os.geteuid() != 0 or min(uid, old_gid, gid) <= 0 or user.pw_gid != gid or old_gid == gid:
        raise ValueError('Docker data migration requires the corrected guest account and its former GID')
    daemon = subprocess.run(['pgrep', '--euid', str(uid), '--exact', 'dockerd'],
                            capture_output=True, timeout=30)
    if daemon.returncode == 0:
        raise ValueError('stop rootless Docker before migrating its data')
    if daemon.returncode != 1:
        daemon.check_returncode()
    root = Path(user.pw_dir) / '.local/share/docker'
    if root.resolve(strict=True) != root:
        raise ValueError(f'Docker data path contains a symlink: {root}')
    mounts = json.loads(subprocess.check_output(
        ['findmnt', '--json', '--list', '--output', 'TARGET'], text=True, timeout=30))['filesystems']
    if any(Path(mount['target']).is_relative_to(root) for mount in mounts):
        raise ValueError(f'unmount filesystems under {root} before migrating Docker data')
    target = subprocess.check_output(['findmnt', '-n', '-o', 'TARGET', '-T', str(root)],
                                     text=True, timeout=30).strip()
    if target != '/':
        raise ValueError(f'Docker data is outside the guest root filesystem: {root}')

    def update(path):
        metadata = path.lstat()
        if metadata.st_gid != old_gid:
            return
        capability = None
        if stat.S_ISREG(metadata.st_mode):
            try:
                capability = os.getxattr(path, 'security.capability')
            except OSError as error:
                if error.errno != errno.ENODATA:
                    raise
        os.chown(path, -1, gid, follow_symlinks=False)
        if not stat.S_ISLNK(metadata.st_mode) and path.lstat().st_mode != metadata.st_mode:
            path.chmod(stat.S_IMODE(metadata.st_mode))
        if capability is not None:
            os.setxattr(path, 'security.capability', capability)

    def raise_walk_error(error):
        raise error

    for directory, subdirectories, files in os.walk(root, topdown=False, onerror=raise_walk_error):
        parent = Path(directory)
        for name in (*subdirectories, *files):
            update(parent / name)
    update(root)


if __name__ == '__main__':
    provisioning = len(sys.argv) == 1
    ids = ([os.environ['SANDBOX_VIRTIOFS_UID'], os.environ['SANDBOX_VIRTIOFS_GID']]
           if provisioning else sys.argv[1:])
    if ids[0] == '--migrate-docker-from':
        migrate_docker_group(*map(int, ids[1:]))
    elif align_group(*map(int, ids)) and provisioning:
        # Lima enables lingering before system provisioning. Refresh a user
        # manager that already started before it launches rootless Docker.
        subprocess.run(['systemctl', 'try-restart', f'user@{int(ids[0])}.service'], check=True, timeout=60)
