#!/usr/bin/env bash
# Rebuilds the deck from saved results. Usage: PPTX_SKILL=<pptx skill folder> bash presentation/build_all.sh
set -e
cd "$(dirname "$0")"
../.venv/Scripts/python gather_data.py
mkdir -p videos assets
for scene in IntersectionReplay AgentLoop SafetyLayers SeedSplit PlanMorph GreenWaveReplay; do
  # Only refresh a video and its poster frame when the rendered animation has changed.
  if [ ! -f "videos/$scene.mp4" ] || [ "media/videos/anims/1080p30/$scene.mp4" -nt "videos/$scene.mp4" ]; then
    cp -p "media/videos/anims/1080p30/$scene.mp4" "videos/$scene.mp4"
    ffmpeg -y -loglevel error -sseof -0.2 -i "videos/$scene.mp4" -frames:v 1 "assets/poster_$scene.png"
  fi
done
NODE_PATH="$(pwd)/node_modules" node build_deck.js
powershell -NoProfile -ExecutionPolicy Bypass -File embed_videos.ps1
