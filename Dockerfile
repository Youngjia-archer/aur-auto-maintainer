FROM archlinux:base-devel

RUN pacman -Syu --noconfirm --needed git namcap sudo curl \
    && pacman -Scc --noconfirm \
    && useradd -m -G wheel -s /bin/bash builder \
    && echo "builder ALL=(ALL) NOPASSWD: /usr/bin/pacman" > /etc/sudoers.d/builder \
    && chmod 440 /etc/sudoers.d/builder

USER builder
WORKDIR /tmp/build
