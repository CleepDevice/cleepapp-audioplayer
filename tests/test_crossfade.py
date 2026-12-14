#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Unit tests for CrossfadeEngine (GStreamer audiomixer dual-channel)."""

import logging
import unittest
from unittest.mock import Mock, call, patch

from cleep.libs.tests.common import get_log_level

from backend.crossfade import CrossfadeEngine, Gst

LOG_LEVEL = get_log_level()


def _make_elements(names_cycle=None):
    """
    Build a side_effect for ElementFactory.make that returns distinct mocks
    with get_name / get_static_pad / get_request_pad helpers.
    """
    created = []

    def factory(element_type, name=None):
        el = Mock(name=name or element_type)
        el.get_name.return_value = name or element_type
        sink_pad = Mock(name=f"{name}-sink")
        sink_pad.is_linked.return_value = False
        src_pad = Mock(name=f"{name}-src")
        src_pad.link.return_value = Gst.PadLinkReturn.OK
        el.get_static_pad.side_effect = lambda pad_name: (sink_pad if pad_name == "sink" else src_pad)
        mixer_pad = Mock(name=f"{name}-mixer-pad")
        el.get_request_pad.return_value = mixer_pad
        el.get_property.return_value = 1.0
        created.append(el)
        return el

    return factory, created


class TestCrossfadeEngine(unittest.TestCase):
    def setUp(self):
        logging.basicConfig(
            level=LOG_LEVEL,
            format="%(asctime)s %(name)s:%(lineno)d %(levelname)s : %(message)s",
        )

    def _build_engine(self, **kwargs):
        pipeline = Mock(name="pipeline")
        pipeline.get_state.return_value = (None, Gst.State.PLAYING, None)
        bus = Mock()
        bus.pop.return_value = None
        pipeline.get_bus.return_value = bus

        factory, created = _make_elements()

        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory),
        ):
            engine = CrossfadeEngine(logger=logging.getLogger("test"), **kwargs)

        return engine, pipeline, created

    def test_build_pipeline_links_mixer_to_sink(self):
        engine, pipeline, _ = self._build_engine()
        self.assertIsNotNone(engine.pipeline)
        self.assertIsNotNone(engine.mixer)
        self.assertIsNotNone(engine.slots["a"])
        self.assertIsNotNone(engine.slots["b"])
        self.assertEqual(pipeline.add.call_count, 4 + 5 * 2)  # core + 2 slots

    def test_build_pipeline_alsa_sink(self):
        factory, _ = _make_elements()
        pipeline = Mock()
        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory),
        ):
            engine = CrossfadeEngine(audio_sink="alsa", alsa_device="hw:1,0")

        engine.sink.set_property.assert_any_call("device", "hw:1,0")

    def test_play_prepares_active_slot(self):
        engine, pipeline, _ = self._build_engine()
        decode_a = engine.slots["a"]["decode"]

        engine.play("file:///music/a.mp3", volume=0.8)

        decode_a.set_state.assert_any_call(Gst.State.NULL)
        decode_a.set_property.assert_any_call("uri", "file:///music/a.mp3")
        pipeline.set_state.assert_called_with(Gst.State.PLAYING)
        self.assertEqual(engine.target_volume, 0.8)
        self.assertEqual(engine.active_slot, "a")

    def test_crossfade_to_starts_fade_on_idle_slot(self):
        engine, pipeline, _ = self._build_engine()
        engine.play("file:///a.mp3", volume=1.0)

        engine.crossfade_to("file:///b.mp3", duration_ms=2000, volume=0.9)

        self.assertTrue(engine.is_crossfading)
        self.assertEqual(engine._crossfade["outgoing"], "a")
        self.assertEqual(engine._crossfade["incoming"], "b")
        self.assertEqual(engine.slots["b"]["uri"], "file:///b.mp3")
        pipeline.set_state.assert_called_with(Gst.State.PLAYING)

    def test_crossfade_to_zero_duration_falls_back_to_play(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///a.mp3")
        engine.play = Mock()

        engine.crossfade_to("file:///b.mp3", duration_ms=0)

        engine.play.assert_called_with("file:///b.mp3", engine.target_volume)

    def test_process_completes_crossfade(self):
        engine, _, _ = self._build_engine()
        done = Mock()
        engine.on_crossfade_done = done
        engine.play("file:///a.mp3", volume=1.0)
        engine.crossfade_to("file:///b.mp3", duration_ms=100)

        # Force fade to be expired
        engine._crossfade["started_at"] -= 1.0
        engine.process()

        self.assertFalse(engine.is_crossfading)
        self.assertEqual(engine.active_slot, "b")
        engine.slots["a"]["decode"].set_state.assert_called_with(Gst.State.NULL)
        done.assert_called_once()

    def test_should_crossfade(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///a.mp3")
        engine.remaining_ms = Mock(return_value=2500.0)
        decode = engine.slots["a"]["decode"]
        decode.query_duration.return_value = (True, 10 * Gst.SECOND)
        decode.query_position.return_value = (True, 8 * Gst.SECOND)

        self.assertTrue(engine.should_crossfade(3000))
        self.assertFalse(engine.should_crossfade(2000))
        self.assertFalse(engine.should_crossfade(0))

        engine._crossfade = {"outgoing": "a", "incoming": "b"}
        self.assertFalse(engine.should_crossfade(3000))

    def test_should_crossfade_short_track_waits_until_second_half(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///short.mp3")
        decode = engine.slots["a"]["decode"]
        # 2s track, 3s crossfade configured
        decode.query_duration.return_value = (True, 2 * Gst.SECOND)
        decode.query_position.return_value = (True, int(0.2 * Gst.SECOND))
        engine.remaining_ms = Mock(return_value=1800.0)

        self.assertFalse(engine.should_crossfade(3000))

        decode.query_position.return_value = (True, int(1.2 * Gst.SECOND))
        engine.remaining_ms = Mock(return_value=800.0)
        self.assertTrue(engine.should_crossfade(3000))

    def test_remaining_ms(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///a.mp3")
        decode = engine.slots["a"]["decode"]
        decode.query_duration.return_value = (True, 10 * Gst.SECOND)
        decode.query_position.return_value = (True, 7 * Gst.SECOND)

        remaining = engine.remaining_ms()

        self.assertAlmostEqual(remaining, 3000.0, places=0)

    def test_remaining_ms_unknown(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///a.mp3")
        decode = engine.slots["a"]["decode"]
        decode.query_duration.return_value = (False, 0)

        self.assertIsNone(engine.remaining_ms())

    def test_pause_resume_stop(self):
        engine, pipeline, _ = self._build_engine()
        engine.play("file:///a.mp3")

        engine.pause()
        pipeline.set_state.assert_called_with(Gst.State.PAUSED)

        engine.resume()
        pipeline.set_state.assert_called_with(Gst.State.PLAYING)

        engine.stop()
        self.assertFalse(engine._started)
        self.assertIsNone(engine._crossfade)

    def test_set_volume_applies_when_idle(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///a.mp3", volume=0.5)
        vol_el = engine.slots["a"]["volume"]
        vol_el.reset_mock()

        engine.set_volume(0.7)

        vol_el.set_property.assert_called_with("volume", 0.7)

    def test_on_pad_added_links_audio_only(self):
        engine, _, _ = self._build_engine()
        convert = engine.slots["a"]["convert"]
        sink_pad = convert.get_static_pad("sink")
        sink_pad.is_linked.return_value = False

        pad = Mock()
        caps = Mock()
        caps.is_empty.return_value = False
        structure = Mock()
        structure.get_name.return_value = "audio/x-raw"
        caps.get_structure.return_value = structure
        pad.get_current_caps.return_value = caps
        pad.link.return_value = Gst.PadLinkReturn.OK

        engine._on_pad_added(engine.slots["a"]["decode"], pad, convert)

        pad.link.assert_called_with(sink_pad)
        self.assertTrue(engine.slots["a"]["linked"])

    def test_on_pad_added_ignores_video(self):
        engine, _, _ = self._build_engine()
        convert = engine.slots["a"]["convert"]
        pad = Mock()
        caps = Mock()
        caps.is_empty.return_value = False
        structure = Mock()
        structure.get_name.return_value = "video/x-raw"
        caps.get_structure.return_value = structure
        pad.get_current_caps.return_value = caps

        engine._on_pad_added(engine.slots["a"]["decode"], pad, convert)

        pad.link.assert_not_called()

    def test_poll_messages_eos_calls_on_eos(self):
        on_eos = Mock()
        engine, pipeline, _ = self._build_engine(on_eos=on_eos)
        engine.play("file:///a.mp3")

        msg = Mock()
        msg.type = Gst.MessageType.EOS
        msg.src = engine.slots["a"]["decode"]
        bus = pipeline.get_bus.return_value
        bus.pop.side_effect = [msg, None]

        list(engine.poll_messages())

        on_eos.assert_called_once()

    def test_poll_messages_eos_during_crossfade_ignored_for_outgoing(self):
        on_eos = Mock()
        engine, pipeline, _ = self._build_engine(on_eos=on_eos)
        engine.play("file:///a.mp3")
        engine.crossfade_to("file:///b.mp3", duration_ms=1000)

        msg = Mock()
        msg.type = Gst.MessageType.EOS
        msg.src = engine.slots["a"]["decode"]
        bus = pipeline.get_bus.return_value
        bus.pop.side_effect = [msg, None]

        list(engine.poll_messages())

        on_eos.assert_not_called()
        self.assertTrue(engine.is_crossfading)

    def test_poll_messages_eos_incoming_during_crossfade_calls_on_eos(self):
        on_eos = Mock()
        engine, pipeline, _ = self._build_engine(on_eos=on_eos)
        engine.play("file:///a.mp3")
        engine.crossfade_to("file:///b.mp3", duration_ms=1000)

        msg = Mock()
        msg.type = Gst.MessageType.EOS
        msg.src = engine.slots["b"]["decode"]
        bus = pipeline.get_bus.return_value
        bus.pop.side_effect = [msg, None]

        list(engine.poll_messages())

        on_eos.assert_called_once()
        self.assertFalse(engine.is_crossfading)
        self.assertEqual(engine.active_slot, "b")

    def test_process_freezes_fade_while_paused(self):
        engine, pipeline, _ = self._build_engine()
        engine.play("file:///a.mp3", volume=1.0)
        engine.crossfade_to("file:///b.mp3", duration_ms=1000)
        started = engine._crossfade["started_at"]

        pipeline.get_state.return_value = (Gst.StateChangeReturn.SUCCESS, Gst.State.PAUSED, Gst.State.VOID_PENDING)
        engine.process()
        engine.process()

        self.assertTrue(engine.is_crossfading)
        self.assertIn("paused_at", engine._crossfade)

        pipeline.get_state.return_value = (Gst.StateChangeReturn.SUCCESS, Gst.State.PLAYING, Gst.State.VOID_PENDING)
        engine.process()
        self.assertNotIn("paused_at", engine._crossfade)
        self.assertGreaterEqual(engine._crossfade["started_at"], started)

    def test_destroy(self):
        engine, pipeline, _ = self._build_engine()
        engine.play("file:///a.mp3")

        engine.destroy()

        self.assertIsNone(engine.pipeline)
        pipeline.set_state.assert_called_with(Gst.State.NULL)

    def test_log_without_logger(self):
        engine, _, _ = self._build_engine()
        engine.logger = None
        engine._log("info", "silent %s", "ok")

    def test_build_pipeline_creation_failures(self):
        with patch("backend.crossfade.Gst.Pipeline.new", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "Unable to create GStreamer pipeline"):
                CrossfadeEngine(logger=logging.getLogger("test"))

        pipeline = Mock()
        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", return_value=None),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to create audiomixer"):
                CrossfadeEngine(logger=logging.getLogger("test"))

        def make_mixer_only(element_type, name=None):
            if element_type == "audiomixer":
                el = Mock()
                el.find_property.return_value = None
                return el
            return None

        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=make_mixer_only),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to create audioconvert/audioresample"):
                CrossfadeEngine(logger=logging.getLogger("test"))

        def make_alsa_fail(element_type, name=None):
            if element_type == "audiomixer":
                el = Mock()
                el.find_property.return_value = None
                return el
            if element_type in ("audioconvert", "audioresample"):
                return Mock(name=element_type)
            if element_type == "alsasink":
                return None
            return Mock(name=element_type)

        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=make_alsa_fail),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to create alsasink"):
                CrossfadeEngine(audio_sink="alsa", logger=logging.getLogger("test"))

        def make_auto_fail(element_type, name=None):
            if element_type == "audiomixer":
                el = Mock()
                el.find_property.return_value = None
                return el
            if element_type in ("audioconvert", "audioresample"):
                return Mock(name=element_type)
            if element_type == "autoaudiosink":
                return None
            return Mock(name=element_type)

        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=make_auto_fail),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to create autoaudiosink"):
                CrossfadeEngine(logger=logging.getLogger("test"))

    def test_build_pipeline_link_failures(self):
        pipeline = Mock()
        factory, created = _make_elements()

        def link_fail_mixer(other):
            return False

        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory),
        ):
            # After core elements are created, make mixer.link fail
            created_holder = []

            def factory_track(element_type, name=None):
                el = factory(element_type, name)
                created_holder.append((element_type, el))
                if element_type == "audiomixer":
                    el.link.side_effect = link_fail_mixer
                return el

            with patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory_track):
                with self.assertRaisesRegex(RuntimeError, "Unable to link audiomixer"):
                    CrossfadeEngine(logger=logging.getLogger("test"))

        factory2, _ = _make_elements()
        call_n = {"n": 0}

        def factory_convert_link_fail(element_type, name=None):
            el = factory2(element_type, name)
            call_n["n"] += 1
            if element_type == "audiomixer":
                el.link.return_value = True
            if name == "post-convert":
                el.link.return_value = False
            return el

        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory_convert_link_fail),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to link audioconvert"):
                CrossfadeEngine(logger=logging.getLogger("test"))

        factory3, _ = _make_elements()

        def factory_resample_link_fail(element_type, name=None):
            el = factory3(element_type, name)
            if element_type == "audiomixer":
                el.link.return_value = True
            if name == "post-convert":
                el.link.return_value = True
            if name == "post-resample":
                el.link.return_value = False
            return el

        with (
            patch("backend.crossfade.Gst.Pipeline.new", return_value=pipeline),
            patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory_resample_link_fail),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to link audioresample"):
                CrossfadeEngine(logger=logging.getLogger("test"))

    def test_create_slot_element_and_pad_failures(self):
        engine, pipeline, _ = self._build_engine()

        with patch(
            "backend.crossfade.Gst.ElementFactory.make",
            side_effect=lambda t, n=None: None if t == "uridecodebin" else Mock(),
        ):
            with self.assertRaisesRegex(RuntimeError, "Unable to create uridecodebin"):
                engine._create_slot("x")

        factory, _ = _make_elements()
        with patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory):
            engine.mixer.get_request_pad.return_value = None
            with self.assertRaisesRegex(RuntimeError, "Unable to request audiomixer pad"):
                engine._create_slot("y")

        factory2, _ = _make_elements()
        with patch("backend.crossfade.Gst.ElementFactory.make", side_effect=factory2):
            pad = Mock()
            pad.link.return_value = Gst.PadLinkReturn.WRONG_HIERARCHY
            engine.mixer.get_request_pad.return_value = pad
            # queue src pad link fails
            def make_slot_link_fail(element_type, name=None):
                el = factory2(element_type, name)
                if element_type == "queue":
                    src = Mock()
                    src.link.return_value = Gst.PadLinkReturn.WRONG_HIERARCHY
                    el.get_static_pad.side_effect = lambda pad_name: src if pad_name == "src" else Mock()
                return el

            with patch("backend.crossfade.Gst.ElementFactory.make", side_effect=make_slot_link_fail):
                engine.mixer.get_request_pad.return_value = Mock()
                with self.assertRaisesRegex(RuntimeError, "Unable to link slot"):
                    engine._create_slot("z")

    def test_on_pad_added_empty_caps_and_link_fail(self):
        engine, _, _ = self._build_engine()
        convert = engine.slots["a"]["convert"]

        pad = Mock()
        pad.get_current_caps.return_value = None
        pad.query_caps.return_value = None
        engine._on_pad_added(engine.slots["a"]["decode"], pad, convert)

        empty = Mock()
        empty.is_empty.return_value = True
        pad.get_current_caps.return_value = empty
        engine._on_pad_added(engine.slots["a"]["decode"], pad, convert)

        sink_pad = convert.get_static_pad("sink")
        sink_pad.is_linked.return_value = True
        caps = Mock()
        caps.is_empty.return_value = False
        structure = Mock()
        structure.get_name.return_value = "audio/x-raw"
        caps.get_structure.return_value = structure
        pad.get_current_caps.return_value = caps
        engine._on_pad_added(engine.slots["a"]["decode"], pad, convert)

        sink_pad.is_linked.return_value = False
        pad.link.return_value = Gst.PadLinkReturn.WRONG_HIERARCHY
        engine._on_pad_added(engine.slots["a"]["decode"], pad, convert)

    def test_slot_for_decode_unknown(self):
        engine, _, _ = self._build_engine()
        self.assertIsNone(engine._slot_for_decode(Mock()))

    def test_prepare_slot_unlinks_existing(self):
        engine, _, _ = self._build_engine()
        convert_sink = engine.slots["a"]["convert"].get_static_pad("sink")
        convert_sink.is_linked.return_value = True
        peer = Mock()
        convert_sink.get_peer.return_value = peer

        engine._prepare_slot("a", "file:///x.mp3", 0.5)

        peer.unlink.assert_called_with(convert_sink)

    def test_play_clears_other_slot_uri(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///a.mp3")
        engine.slots["b"]["uri"] = "file:///old.mp3"
        decode_b = engine.slots["b"]["decode"]

        engine.play("file:///c.mp3")

        decode_b.set_state.assert_any_call(Gst.State.NULL)
        self.assertIsNone(engine.slots["b"]["uri"])

    def test_process_and_finish_without_fade(self):
        engine, _, _ = self._build_engine()
        engine.process()
        engine._finish_crossfade()

    def test_finish_crossfade_callback_exception(self):
        engine, _, _ = self._build_engine()
        engine.on_crossfade_done = Mock(side_effect=RuntimeError("cb"))
        engine.play("file:///a.mp3")
        engine.crossfade_to("file:///b.mp3", duration_ms=50)
        engine._crossfade["started_at"] -= 1.0
        engine.process()
        self.assertFalse(engine.is_crossfading)

    def test_remaining_ms_edge_cases(self):
        engine, _, _ = self._build_engine()
        engine.play("file:///a.mp3")
        decode = engine.slots["a"]["decode"]
        decode.query_duration.side_effect = Exception("q")
        self.assertIsNone(engine.remaining_ms())

        decode.query_duration.side_effect = None
        decode.query_duration.return_value = (True, 10 * Gst.SECOND)
        decode.query_position.return_value = (False, 0)
        self.assertIsNone(engine.remaining_ms())

        decode.query_position.return_value = (True, 12 * Gst.SECOND)
        self.assertEqual(engine.remaining_ms(), 0.0)

    def test_should_crossfade_edge_cases(self):
        engine, _, _ = self._build_engine()
        self.assertFalse(engine.should_crossfade(1000))  # not started
        engine.play("file:///a.mp3")
        engine.remaining_ms = Mock(return_value=None)
        self.assertFalse(engine.should_crossfade(1000))

        engine.remaining_ms = Mock(return_value=500.0)
        decode = engine.slots["a"]["decode"]
        decode.query_duration.side_effect = Exception("x")
        self.assertTrue(engine.should_crossfade(1000))

        decode.query_duration.side_effect = None
        decode.query_duration.return_value = (False, 0)
        decode.query_position.return_value = (True, 0)
        self.assertTrue(engine.should_crossfade(1000))

    def test_stop_skips_empty_slots(self):
        engine, _, _ = self._build_engine()
        engine.slots["b"] = None
        engine.stop()
        self.assertFalse(engine._started)

    def test_destroy_release_pad_exception(self):
        engine, pipeline, _ = self._build_engine()
        engine.mixer.release_request_pad.side_effect = Exception("pad")
        engine.destroy()
        self.assertIsNone(engine.pipeline)

    def test_destroy_skips_slot_without_mixer_pad(self):
        engine, _, _ = self._build_engine()
        engine.slots["a"]["mixer_pad"] = None
        engine.slots["b"] = None
        engine.destroy()
        self.assertIsNone(engine.pipeline)

    def test_get_state_variants(self):
        engine, pipeline, _ = self._build_engine()
        self.assertEqual(engine.get_state(), "stopped")
        engine._started = True
        pipeline.get_state.return_value = (None, Gst.State.PLAYING, None)
        self.assertEqual(engine.get_state(), "playing")
        pipeline.get_state.return_value = (None, Gst.State.PAUSED, None)
        self.assertEqual(engine.get_state(), "paused")
        pipeline.get_state.return_value = (None, Gst.State.NULL, None)
        self.assertEqual(engine.get_state(), "stopped")
        engine.pipeline = None
        self.assertEqual(engine.get_state(), "stopped")

    def test_poll_messages_error_and_callback_fail(self):
        on_error = Mock(side_effect=RuntimeError("err-cb"))
        engine, pipeline, _ = self._build_engine(on_error=on_error)
        engine.play("file:///a.mp3")
        msg = Mock()
        msg.type = Gst.MessageType.ERROR
        msg.parse_error.return_value = ("err", "debug")
        bus = pipeline.get_bus.return_value
        bus.pop.side_effect = [msg, None]
        list(engine.poll_messages())
        on_error.assert_called_once()

    def test_poll_messages_yields_other_types(self):
        engine, pipeline, _ = self._build_engine()
        engine.play("file:///a.mp3")
        tag = Mock()
        tag.type = Gst.MessageType.TAG
        bus = pipeline.get_bus.return_value
        bus.pop.side_effect = [tag, None]
        messages = list(engine.poll_messages())
        self.assertEqual(messages, [tag])

    def test_poll_messages_without_pipeline(self):
        engine, _, _ = self._build_engine()
        engine.pipeline = None
        self.assertEqual(list(engine.poll_messages()), [])

    def test_handle_eos_idle_slot_and_callback_exceptions(self):
        on_eos = Mock(side_effect=RuntimeError("eos-cb"))
        engine, pipeline, _ = self._build_engine(on_eos=on_eos)
        engine.play("file:///a.mp3")

        # idle slot EOS ignored
        msg = Mock()
        msg.type = Gst.MessageType.EOS
        msg.src = engine.slots["b"]["decode"]
        engine._handle_eos(msg)
        on_eos.assert_not_called()

        # active EOS with failing callback
        msg.src = engine.slots["a"]["decode"]
        engine._handle_eos(msg)
        on_eos.assert_called_once()

        # incoming during crossfade with failing callback
        on_eos.reset_mock()
        engine.crossfade_to("file:///b.mp3", duration_ms=1000)
        msg.src = engine.slots["b"]["decode"]
        engine._handle_eos(msg)
        on_eos.assert_called_once()
        self.assertFalse(engine.is_crossfading)


if __name__ == "__main__":
    unittest.main()
