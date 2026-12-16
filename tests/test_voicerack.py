"""Windows smoke tests. No audio devices opened, no third-party VST3 required."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import rack
from rack import np, chains


class VoiceRackTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.folder = Path(self.work.name)
        self.audio = np.random.default_rng(42).normal(0, .07, (480, 2)).astype('float32')

    def test_builtin_processing(self):
        engine = rack.Engine()
        for effect in rack.FX:
            with self.subTest(effect=effect):
                engine.slots = [rack.Slot(effect)]
                result = engine.process(self.audio)
                self.assertEqual(result.shape, self.audio.shape)
                self.assertTrue(np.isfinite(result).all())
                self.assertLessEqual(float(np.abs(result).max()), .981)

    def test_bypass_mute_and_channel_mix(self):
        engine = rack.Engine()
        engine.bypass = True
        for channel, expected in enumerate((self.audio[:, 0], self.audio[:, 1], self.audio.mean(axis=1))):
            engine.ch = channel
            result = engine.process(self.audio)
            np.testing.assert_allclose(result[:, 0], expected)
            np.testing.assert_allclose(result[:, 1], expected)
        engine.mute = True
        self.assertFalse(engine.process(self.audio).any())

    def test_monitor_only_does_not_change_send_gain(self):
        engine = rack.Engine()
        engine.bypass = engine.preview = True
        result = np.empty_like(self.audio)
        engine.callback(self.audio, result, len(result), None, False)
        np.testing.assert_allclose(result[:, 0], self.audio[:, 0] * .2)
        engine.preview = False
        engine.callback(self.audio, result, len(result), None, False)
        np.testing.assert_allclose(result[:, 0], self.audio[:, 0])

    def test_export_and_reload_all_presets(self):
        for name in rack.PRESETS:
            with self.subTest(preset=name):
                slots = rack.preset(name)
                path = self.folder / (name + '.vrack')
                chains.export_chain(path, slots, [2, -4])
                data = json.loads(path.read_text('utf8'))
                self.assertEqual(set(data), {'format', 'version', 'slots', 'gains'})
                entries, gains = chains.read_chain(path, rack.FX)
                self.assertEqual(gains, [2, -4])
                restored = [chains.instantiate(i, rack.Slot, rack.pb) for i in entries]
                self.assertEqual([s.dump() if s else None for s in restored],
                                 [s.dump() if s else None for s in slots])

    def test_example_needs_no_plugins(self):
        items, gains = chains.read_chain(ROOT / 'Presets' / '月球客服.vrack', rack.FX)
        self.assertEqual(len(items), 10)
        self.assertTrue(all(i['key'] in rack.FX for i in items if i))
        engine = rack.Engine()
        engine.slots = [chains.instantiate(i, rack.Slot, rack.pb) for i in items]
        engine.pre, engine.post = gains
        self.assertTrue(np.isfinite(engine.process(self.audio)).all())

    def test_invalid_input_and_missing_plugins(self):
        for suffix, content in [('.fst', b'FLhd'), ('.vrack', b'{}'), ('.json', b'bad')]:
            path = self.folder / ('bad' + suffix)
            path.write_bytes(content)
            with self.assertRaises(ValueError):
                chains.read_chain(path, rack.FX)
        items = [{'file': 'missing.vst3'}]
        chains.resolve(items, [])
        self.assertIn('issue', items[0])
        self.assertIsNone(chains.instantiate(items[0], rack.Slot, rack.pb))

    def test_first_run_without_virtual_cable(self):
        speakers = dict(name='Speakers', hostapi=0, max_input_channels=0,
                        max_output_channels=2, index=1)
        root = rack.tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        with patch.object(rack, 'ROOT', self.folder), patch.object(rack, 'STATE', self.folder/'session.json'), \
             patch.object(rack.sd, 'query_devices', return_value=[speakers]), \
             patch.object(rack.sd, 'query_hostapis', return_value={'name': 'Windows WASAPI'}), \
             patch.object(rack.sd, 'Stream') as stream:
            app = rack.App(root)
            root.update()
            self.assertEqual(app.dst.get(), '')
            with self.assertRaisesRegex(ValueError, 'WASAPI'):
                app.toggle()
            app.ins['Mic'] = 0
            app.src.set('Mic')
            with self.assertRaisesRegex(ValueError, '发送至'):
                app.toggle()
            stream.assert_not_called()


if __name__ == '__main__':
    unittest.main()
