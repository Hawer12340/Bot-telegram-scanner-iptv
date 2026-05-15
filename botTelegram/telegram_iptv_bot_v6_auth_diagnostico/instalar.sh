#!/data/data/com.termux/files/usr/bin/bash
set -e

DEST="$HOME/telegram_iptv_bot"

echo "======================================"
echo " Bot IPTV V6 - Instalador Termux"
echo "======================================"
echo ""

pkg update -y
pkg install python unzip nano -y

mkdir -p "$DEST"
cp -f app.py "$DEST/app.py"
cp -f .env "$DEST/.env"
cp -f requirements.txt "$DEST/requirements.txt"
cp -f COMANDOS_V6.txt "$DEST/COMANDOS_V6.txt"

cd "$DEST"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

echo ""
echo "✅ Pronto. Iniciando o bot..."
python app.py
