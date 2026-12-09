# slyde physical output check

Extract the slyde release and this fixture. Open `hardware-check.json` using
the extracted application. This fixture plays for 40 seconds at normal speed.
It uses the same synthetic still and video as the automated media probe.

Run the checks separately and restart the show as needed.

1. Select the intended audio output and a second display at a different scale.
   Start playback and show the audience window on that display. Check that the
   picture stays within the display and that the operator controls appear only
   on the primary display. Listen for a quiet pulse each second.
2. Observe the cut from the red still to the moving test pattern. At 12 seconds
   the higher-pitched pulse, the first video frame and the **Timing cue** caption
   share one authored instant. Record any visible or audible offset. For a
   measured result, record the physical screen and speaker together, and include
   the recording frame rate and any known capture offset.
3. During the final red still, disconnect the audience display and confirm
   that playback pauses, sound stops, and the audience window closes without
   moving to the operator display. Reconnect it and select the display again
   before resuming.
4. On a fresh run, disconnect the selected audio device during the final still.
   Confirm that the show pauses and reports the change. Select an available
   device, resume explicitly, and check that Stop and Quit silence output.
5. Save a run report and confirm that it opens as JSON and records the run’s
   playback actions. Keep the report with the result, along with OS version,
   CPU architecture, display scaling, output device and archive SHA-256.

Generate the fixture from a slyde checkout with
`uv run --no-sync python scripts/hardware_fixture.py`. The ZIP appears in `dist/`.
The extracted fixture can be used without Python or the checkout.
