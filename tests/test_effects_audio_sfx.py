"""Unit tests for video effects, masks, transitions, generators, audio FX, ducking, and SFX."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fcp_cli.core.document import FCPDocument
from fcp_cli.core.media import MediaInfo
from fcp_cli.core.timecode import RationalTime
from fcp_cli.ops.audio_ops import (
    add_audio_effect,
    add_music,
    add_sfx,
    duck_audio,
    enhance_audio,
    mute_audio_range,
    set_pan,
    set_volume,
)
from fcp_cli.ops.effects_ops import (
    add_flash_frame,
    add_generator,
    add_masked_video_effect,
    add_transition,
    add_video_effect,
    list_clip_effects,
    remove_transition,
    remove_video_effect,
    toggle_video_effect,
)
from fcp_cli.ops.timeline_ops import add_clip


def _fake_video(name: str = "v", duration: str = "20s") -> MediaInfo:
    return MediaInfo(
        path=f"/tmp/{name}.mov",
        uri=f"file:///tmp/{name}.mov",
        name=name,
        media_kind="video_audio",
        duration=RationalTime.parse(duration),
        width=1920,
        height=1080,
        frame_duration=RationalTime.parse("1/60s"),
        fps=60.0,
        video_codec="hevc",
        audio_codec="aac",
        audio_channels=2,
        audio_sample_rate=48000,
        audio_streams=1,
        video_streams=1,
        color_space="1-1-1 (Rec. 709)",
    )


def _fake_audio(name: str = "a", duration: str = "30s") -> MediaInfo:
    return MediaInfo(
        path=f"/tmp/{name}.wav",
        uri=f"file:///tmp/{name}.wav",
        name=name,
        media_kind="audio_only",
        duration=RationalTime.parse(duration),
        audio_codec="pcm_s16le",
        audio_channels=2,
        audio_sample_rate=48000,
        audio_streams=1,
    )


class TestEffectsAudioSFX(unittest.TestCase):
    def test_video_effects_transitions_generators_and_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "fx.fcpxml"
            doc = FCPDocument.create(out, project_name="FX Test", fps=60)
            with patch("fcp_cli.ops.timeline_ops.probe_media", return_value=_fake_video()):
                add_clip(doc, "/tmp/c1.mov", in_time="1s", duration="4s")
                add_clip(doc, "/tmp/c2.mov", in_time="1s", duration="4s")
                add_clip(doc, "/tmp/c3.mov", in_time="1s", duration="4s")

            add_video_effect(doc, "@0", "gaussian-blur", params={"Amount": 12}, keyframed_params={"Amount": [("0s", "0"), ("1s", "20")]})
            add_video_effect(doc, "@0", "vignette")
            add_video_effect(doc, "@1", "handheld")
            add_masked_video_effect(doc, "@1", "pixelate", mask_params={"Radius": 100}, effect_params={"Scale": 30})
            toggle_video_effect(doc, "@0", "vignette", False)
            self.assertEqual(len(list_clip_effects(doc, "@0")["video_effects"]), 2)
            remove_video_effect(doc, "@0", "vignette")
            self.assertEqual(len(list_clip_effects(doc, "@0")["video_effects"]), 1)

            add_transition(doc, 0, "cross-dissolve", duration="0.5s")
            add_transition(doc, 1, "flash", duration="0.4s")
            add_generator(doc, "solid", duration="2s", lane=0, color="black")
            add_flash_frame(doc, at_time="4s", duration_frames=3, color="white", lane=5)
            remove_transition(doc, 1)
            add_transition(doc, 1, "dip-to-color", duration="0.5s")

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())

    def test_audio_fx_bundles_ducking_and_sfx_dtd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "audio.fcpxml"
            doc = FCPDocument.create(out, project_name="Audio Test", fps=60)
            with patch("fcp_cli.ops.timeline_ops.probe_media", side_effect=lambda p: _fake_audio(Path(p).stem) if str(p).endswith((".wav", ".mp3", ".caf")) else _fake_video(Path(p).stem)):
                with patch("fcp_cli.ops.audio_ops.probe_media", return_value=_fake_audio("music", "30s")):
                    add_clip(doc, "/tmp/main.mov", in_time="2s", duration="10s", audio_role="dialogue")
                    enhance_audio(doc, "@0", voice_isolation=50, loudness_amount=20, noise_reduction=15, hum_frequency=60, eq_mode="voice_enhance")
                    set_volume(doc, "@0", db=-1.5, fade_in="0.2s", fade_out="0.3s")
                    set_pan(doc, "@0", 0.0)
                    mute_audio_range(doc, "@0", "2s", "0.5s")

                    # AudioUnit & .effectBundle preset chain
                    au_res = add_audio_effect(doc, "@0", "compressor")
                    self.assertTrue(au_res["uid"].startswith("AudioUnit: 0x"))
                    bundle_res = add_audio_effect(doc, "@0", "telephone")
                    self.assertIn("bundle", bundle_res)

                    # Background music + ducking
                    m_res = add_music(doc, "/tmp/music.mp3", at_time="0s", duration="10s", volume_db=-8.0, lane=-10)
                    duck_res = duck_audio(doc, f"id:{m_res['id']}", intervals=[(1.0, 4.0), (6.0, 8.5)], base_db=-8.0, duck_db=-22.0)
                    self.assertEqual(duck_res["windows"], 2)

                    # Real SFX lookup from Apple Sound Effects catalog!
                    sfx_res = add_sfx(doc, "whoosh", at_time="3s", volume_db=-10.0)
                    self.assertTrue(Path(sfx_res["sfx_file"]).exists())

            val = doc.save(validate=True)
            self.assertTrue(val.valid, val.to_dict())


if __name__ == "__main__":
    unittest.main()
