#!/bin/sh

set -e

# Keep the actual script's $0 and both library sources, but never dispatch main.
mode=$1
DOAS_USER=
SUDO_USER=
dpkg() { :; }
set -- :
# shellcheck source=libexec/setup/setup_sudo.sh
. "$0"

record() {
	"$FIXTURE_PYTHON" "$FIXTURE_RECORDER" "$@"
}

if [ "$mode" = prompt ]; then
	should_copy_global "$FIXTURE_NAME" "$FIXTURE_DEST" "$FIXTURE_SOURCE"
	exit "$?"
fi

if [ "$mode" = pcscd-socket ] || [ "$mode" = pcscd-service ]; then
	exists() {
		[ "$1" = pcscd ] || [ "$1" = systemctl ]
	}
	systemctl() {
		record systemctl "$@"
		if [ "$1" = cat ] && [ "$2" = pcscd.socket ]; then
			[ "$mode" = pcscd-socket ]
		fi
	}
	setup_pcscd
	exit "$?"
fi

if [ "$mode" = reload-systemd ] || [ "$mode" = reload-no-systemd ]; then
	exists() {
		[ "$mode" = reload-systemd ] && [ "$1" = systemctl ]
	}
	systemctl() { record systemctl "$@"; }
	reload_systemd_after_globals
	exit "$?"
fi

if [ "$mode" = dev-shm-capacity ] \
	|| [ "$mode" = dev-shm-capacity-missing ] \
	|| [ "$mode" = dev-shm-capacity-unloaded ]
then
	exists() { [ "$1" = systemctl ]; }
	installed_global_matches() {
		record installed_global_matches "$@"
		[ "$mode" != dev-shm-capacity-missing ]
	}
	systemctl() {
		record systemctl "$@"
		if [ "$1" = show ]; then
			if [ "$mode" = dev-shm-capacity-unloaded ]; then
				printf 'error\n'
			else
				printf 'loaded\n'
			fi
		fi
	}
	setup_dev_shm_capacity
	exit "$?"
fi

if [ "$mode" = tailscale-ssh ] \
	|| [ "$mode" = tailscale-ssh-missing ] \
	|| [ "$mode" = tailscale-ssh-unloaded ] \
	|| [ "$mode" = tailscale-ssh-enable-failure ]
then
	exists() { [ "$1" = systemctl ]; }
	installed_global_matches() {
		record installed_global_matches "$@"
		[ "$mode" != tailscale-ssh-missing ] || [ "$1" != global/sshd-tailscale.conf ]
	}
	systemctl() {
		record systemctl "$@"
		if [ "$1" = show ]; then
			if [ "$mode" = tailscale-ssh-unloaded ] && [ "$4" = tailscale-ssh.target ]; then
				printf 'error\n'
			else
				printf 'loaded\n'
			fi
		elif [ "$1" = enable ] && [ "$mode" = tailscale-ssh-enable-failure ]; then
			return 19
		fi
	}
	setup_tailscale_ssh
	exit "$?"
fi

if [ "$mode" = install-tailscale-ssh ]; then
	copy_globals() { record copy_globals "$@"; }
	# Called from the sourced installer.
	# shellcheck disable=SC2329
	reload_systemd_after_globals() { record reload_systemd_after_globals; }
	setup_tailscale_ssh() { record setup_tailscale_ssh; }
	install_tailscale_ssh
	exit "$?"
fi

if [ "$mode" = install-dev-shm-capacity ]; then
	copy_globals() { record copy_globals "$@"; }
	setup_dev_shm_capacity() { record setup_dev_shm_capacity; }
	install_dev_shm_capacity
	exit "$?"
fi

# Tripwires for account and file mutations in the sourced installer.
# shellcheck disable=SC2317
if [ "$mode" = global-without-browser ]; then
	# shellcheck disable=SC2329
	groupadd() { record unexpected-groupadd "$@"; return 99; }
	# shellcheck disable=SC2329
	useradd() { record unexpected-useradd "$@"; return 99; }
	# shellcheck disable=SC2329
	usermod() { record unexpected-usermod "$@"; return 99; }
	# shellcheck disable=SC2329
	chmod() { record unexpected-chmod "$@"; return 99; }
	# shellcheck disable=SC2329
	chown() { record unexpected-chown "$@"; return 99; }
	# Exercise main's registration without running unrelated host setup.
	exists() { return 1; }
	install_security() { :; }
	install_device() { :; }
	copy_globals() { :; }
	reload_systemd_after_globals() { :; }
	setup_dev_shm_capacity() { :; }
	setup_tailscale_ssh() { :; }
	setup_pcscd() { :; }
	remove_unwanted() { :; }
	encrypt() { :; }
	main
	exit "$?"
fi

# No privileged command or profile installation escapes this fixture.
setup_fscrypt_profile() { record setup_fscrypt_profile; }
fscrypt() { record fscrypt "$@"; }
df() {
	record df "$@"
	printf 'Filesystem\n%s\n' "$FIXTURE_DEVICE"
}
dumpe2fs() {
	record dumpe2fs "$@"
	printf 'Filesystem features: ext_attr\n'
}
tune2fs() { record tune2fs "$@"; }
mv() { record mv "$@"; }
mkdir() { record mkdir "$@"; }
chown() { record chown "$@"; }
rsync() { record rsync "$@"; }
rm() { record rm "$@"; }
cp() { record unexpected-cp "$@"; return 99; }

my_home=$FIXTURE_HOME
SUDO_USER=$FIXTURE_USER
if [ "$mode" = failed-read ]; then
	# A failed read must not authorize deletion using an old affirmative reply.
	REPLY=y
	read() { return 1; }
fi
encrypt_home_dir
