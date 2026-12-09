# Media probe fixtures

These fixtures are synthetic. Generate them from the repository root with FFmpeg.

```sh
ffmpeg -n -f lavfi -i testsrc2=size=128x72:rate=30:duration=2 -an -c:v libx264 -pix_fmt yuv420p -g 15 -movflags +faststart test/fixtures/probe.mp4
ffmpeg -n -f lavfi -i sine=frequency=440:sample_rate=48000:duration=2 -c:a pcm_s16le test/fixtures/probe.wav
ffmpeg -n -f lavfi -i color=c=red:size=128x72 -frames:v 1 -threads 1 test/fixtures/probe.png
```

The probe plays no audio through system speakers. It counts decoded audio frames.
After regenerating the PNG or MP4, update its byte length and SHA-256 in
`probe.json`.
