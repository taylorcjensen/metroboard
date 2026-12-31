"""Live light effects share the projection, not the train animation clock."""
import unittest
from unittest.mock import patch

from metro import lights
from metro.core import Board, CITY, NORMAL
from metro.wave import WAVE
from test_arrival import NOW
from test_c3 import kernels
from test_standalone import atlas, row
from test_wave import small
from tools.simulate import preview


def city():
    a = atlas()
    # Three locations, a nearby empty light and a distant dark column.
    a.xy = bytes((60, 130, 190, 70, 90, 60, 60, 110)) + bytes(2 * (a.size - 4))
    b = Board(a)
    b.control.change("brightness", 255)
    part = b.stage()
    row(part, "3", "111N", 1)
    row(part, "A", "225S", 2)
    row(part, "Q", "XYZN", 2, 1, NOW + 100)
    b.commit("irt", part, NOW, NOW)
    return b


class LiveEffects(unittest.TestCase):
    def test_colors_sections_and_curtains(self):
        b = city()
        c = b.control
        c.change("effect", "Subway Symphony")
        b.draw(0, NOW)
        together = bytes(b.draw(85, NOW))
        self.assertEqual((together[0], together[5]), (255, 255))
        answer = b.draw(710, NOW)
        self.assertGreater(answer[5], answer[0])
        self.assertFalse(any(answer[6:]))
        c.change("effect", "Northern Lights")
        sky = bytes(b.draw(800, NOW))
        self.assertTrue(any(sky[9:12]))
        self.assertFalse(any(sky[12:]))
        c.change("route", "A")
        self.assertFalse(any(b.draw(900, NOW)[:3]))
        c.change("spotlight", "3")
        self.assertFalse(any(b.draw(1100, NOW)[3:6]))
        c.change("route", "All trains")
        c.change("effect", "Breathing City")
        first = bytes(b.draw(1200, NOW))
        self.assertGreater(first[0], first[2])
        self.assertGreater(first[5], first[3])
        self.assertFalse(any(first[6:]))
        self.assertGreater(sum(b.draw(4700, NOW)), sum(first))

    def test_fresh_reports_filters_and_dimmer_on_both_paths(self):
        for native in (None, kernels()):
            with patch.object(lights, "_c3", native):
                for effect in CITY:
                    with self.subTest(effect=effect):
                        b = city()
                        c = b.control
                        self.assertTrue(c.change("effect", effect))
                        first = bytes(b.draw(0, NOW))
                        # Sample an accent, not a rest for both test lines.
                        lit = bytes(b.draw(710, NOW))
                        self.assertNotEqual(lit[:12], first[:12])
                        c.change("brightness", 120)
                        mixed = b.draw(710, NOW)
                        self.assertEqual(mixed, lit)  # no master gain baked into the scene
                        self.assertEqual(preview(mixed, c.values["brightness"]),
                                         bytes((v*120+127)//255 for v in lit))
                        c.change("route", "A")
                        c.change("direction", "Northbound")
                        self.assertFalse(any(b.draw(1800, NOW)))
                        c.change("direction", "Both")
                        self.assertTrue(any(b.draw(1950, NOW)))
                        self.assertFalse(any(b.draw(2000, NOW+61)))
                        b.commit("irt", b.stage(), NOW+62, NOW+62)
                        self.assertFalse(any(b.draw(2100, NOW+62)))
                        c.change("effect", NORMAL)
                        self.assertFalse(any(b.draw(2300, NOW+62)))

    def test_activity_changes_tempo_without_resetting_breath(self):
        b = city()
        b.control.change("effect", "Breathing City")
        b.draw(0, NOW)
        scene = b.renderer.scene
        frame = bytes(b.draw(2500, NOW))
        rate = scene.rate
        for i in range(10, 90):
            b.renderer.wanted[i] = 1
        scene.update()
        self.assertGreater(scene.rate, rate)
        self.assertEqual(b.draw(2500, NOW)[:6], frame[:6])

    def test_resume_after_wake(self):
        b = Board(small())
        c = b.control
        part = b.stage()
        row(part, "3", "301N", 1)
        b.commit("irt", part, NOW, NOW)
        for effect in CITY:
            c.change("effect", effect)
            b.draw(0, NOW)
            c.change("power", False)
            self.assertFalse(any(b.draw(20, NOW)))
            c.change("power", True)
            b.draw(60, NOW)
            self.assertEqual(c.values["effect"], WAVE)
            b.draw(60 + c.wave.full, NOW)
            scene = b.renderer.scene
            self.assertTrue(any(b.draw(60 + c.wave.duration, NOW)))
            self.assertIs(b.renderer.scene, scene)
            self.assertEqual(c.values["effect"], effect)
