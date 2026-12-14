#!/usr/bin/env bash
# Restart the two recorders (RFQ feed + leg prices). Needs the SANDISK SSD plugged in: data/raw is on it.
cd "$(dirname "$0")"
if [ ! -d "/Volumes/SANDISK SSD/totalis-takehome/raw" ]; then echo "SSD not mounted: plug it in first"; exit 1; fi
pgrep -f rfqbot.listener >/dev/null || nohup caffeinate -i python3 -m rfqbot.listener >> logs/listener.log 2>&1 &
pgrep -f rfqbot.marketdata >/dev/null || nohup caffeinate -i python3 -m rfqbot.marketdata >> logs/marketdata.log 2>&1 &
sleep 2; pgrep -fl "rfqbot\.(listener|marketdata)" | grep -v caffeinate
