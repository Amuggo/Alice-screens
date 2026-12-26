#!/usr/bin/env bash
# Fedora: ставит зависимости и добавляет ярлык «Alice Screens» в меню приложений.
set -euo pipefail
DIR="$(dirname "$(readlink -f "$0")")"
sudo dnf install -y python3 python3-pip python3-gobject gtk3 webkit2gtk4.1
chmod +x "$DIR/run.sh"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/alice-screens.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Alice Screens
Comment=Экраны для Яндекс Станции
Exec=$DIR/run.sh --window
Path=$DIR
Icon=multimedia-player
Terminal=false
Categories=AudioVideo;Audio;
DESK
echo "Готово. Запуск: $DIR/run.sh --window  (или ярлык Alice Screens в меню)"
