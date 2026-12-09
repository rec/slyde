"""Package the sealed show used to qualify physical output devices."""

import wave
from hashlib import file_digest
from json import dumps, loads
from math import sin, tau
from pathlib import Path
from shutil import copy2, make_archive
from struct import pack

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'test' / 'fixtures'
SAMPLE_RATE = 48_000
CLIP_START = 12
SHOW_SECONDS = 40


def write_audio(path: Path) -> None:
    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
        for second in range(SHOW_SECONDS):
            frequency = 880 if second == CLIP_START else 440
            pulse_frames = SAMPLE_RATE // 10
            samples = [
                round(
                    4000
                    * sin(tau * frequency * i / SAMPLE_RATE)
                    * min(i, pulse_frames - 1 - i, 240)
                    / 240
                )
                for i in range(pulse_frames)
            ]
            audio.writeframes(pack(f'<{pulse_frames}h', *samples))
            audio.writeframes(bytes(2 * (SAMPLE_RATE - pulse_frames)))


def main() -> None:
    staging = ROOT / 'dist' / 'slyde-hardware-check'
    staging.mkdir(parents=True, exist_ok=True)
    for filename in ('probe.png', 'probe.mp4', 'HARDWARE.md'):
        copy2(FIXTURES / filename, staging / filename)
    copy2(ROOT / 'LICENSE', staging / 'LICENSE')
    sound = staging / 'probe.wav'
    write_audio(sound)
    with sound.open('rb') as file:
        digest = file_digest(file, 'sha256').hexdigest()
    score = loads((FIXTURES / 'probe.json').read_bytes())
    score.update(name='hardware-check', title='slyde physical output check')
    body = score['body']
    body['assets'][2]['content'] = {
        'byte_length': sound.stat().st_size,
        'sha256': digest,
    }
    first, clip = body['items']
    first['duration'] = CLIP_START * 1000
    body['items'].append(
        {
            **first,
            'name': 'device-check',
            'duration': (SHOW_SECONDS - CLIP_START) * 1000 - clip['duration'],
        }
    )
    body.pop('transitions')
    caption = body['captions'][0]['captions'][0]
    caption.update(
        start=CLIP_START * 1000,
        end=CLIP_START * 1000 + clip['duration'],
        text='Timing cue',
    )
    body['accompaniment'].update(source_start=0, source_end=SHOW_SECONDS * 1000)
    (staging / 'hardware-check.json').write_text(
        dumps(score, indent=2) + '\n', encoding='utf-8'
    )
    print(
        make_archive(
            str(staging), 'zip', root_dir=staging.parent, base_dir=staging.name
        )
    )


if __name__ == '__main__':
    main()
