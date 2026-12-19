import json
import unittest
from unittest.mock import patch
from pathlib import Path
import continuidad
import sense
from maniobras import Pool, PoolLevels, Swim, drone_segment
from situacion import Duo, room_for_drive


def events(*lines):
    return ["[Behaviour] " + s for s in lines]


PAIR = {"usr_aa": "A", "usr_bb": "B"}
ENTER = events("Joining wrld_test:1", "OnPlayerJoined A (usr_aa)",
               'Initialized PlayerAPI "A" is local')
B = events("OnPlayerJoined B (usr_bb)")


class GuideTests(unittest.TestCase):
    def test_index_and_mcp_without_sampling(self):
        with patch.object(sense, "observe", side_effect=AssertionError):
            index = continuidad.guide()
            self.assertIsNone(index["live"])
            self.assertFalse(index["motor_authority"])
            for name, record in index["actividades"].items():
                self.assertEqual(record["faltan"], [])
                msg = sense.rpc("tools/call", dict(name="sna_guide", arguments={"actividad": name}))
                self.assertEqual(json.loads(msg["content"][0]["text"])["actividades"], {name: record})

    def test_no_arbitrary_reads(self):
        for arg in [{"actividad": "../trial.local.json"}, {"actividad": None},
                    {"accion": "mover"}, {"actividad": []}]:
            with self.assertRaises(ValueError):
                sense.rpc("tools/call", dict(name="sna_guide", arguments=arg))

    def test_missing_source_is_not_a_connection(self):
        info = continuidad.guide("carretera", Path(__file__)/"missing")
        self.assertIsNone(info["actividades"]["carretera"]["adaptador_local"])
        self.assertIn("happo_nav.py", info["actividades"]["carretera"]["faltan"])
        self.assertFalse(info["vinculo_guardado"])


class Rooms(unittest.TestCase):
    def test_voice_waits_again_after_portal_and_guests(self):
        d = Duo("A", "B", PAIR)
        for msg in ENTER+B:
            d.line(msg)
        self.assertFalse(d.ready(0))
        self.assertTrue(d.ready(.5))
        d.line(events("Destination set: elsewhere")[0])
        self.assertFalse(d.ready(1))
        for msg in ENTER+B:
            d.line(msg)
        self.assertFalse(d.ready(2))
        self.assertTrue(d.ready(2.5))
        d.line(events("OnPlayerJoined C (usr_cc)")[0])
        self.assertFalse(d.ready(3))
        d.line(events("OnPlayerLeftRoom")[0])
        self.assertFalse(d.ready(4))
        d.line(events("OnPlayerLeft C (usr_cc)")[0])
        self.assertFalse(d.ready(5))
        self.assertTrue(d.ready(5.5))

    def test_pinned_instance(self):
        def room(lines, **kw):
            return room_for_drive(lines,"A","B",PAIR,"wrld_test",**kw)
        self.assertEqual(room(ENTER+B), ("wrld_test:1",2))
        self.assertEqual(room(ENTER, solo=True)[1], 1)
        for bad in [ENTER, ENTER+events("OnPlayerJoined B (usr_cc)"),
                    ENTER+B+events("OnDisconnected"), ENTER+B+events("OnPlayerLeftRoom"),
                    events("Joining wrld_other:1")+ENTER[1:]+B]:
            with self.assertRaises(ValueError):
                room(bad)
        room2 = events("Joining wrld_test:2")+ENTER[1:]+B
        with self.assertRaises(ValueError):
            room(room2, pinned="wrld_test:1")
        self.assertEqual(room(room2)[0],"wrld_test:2")


class Maneuvers(unittest.TestCase):
    def test_pool_requires_ground(self):
        p=Pool()
        self.assertEqual(p.step(0,0,2).phase,"approach")
        for i in range(1,28):
            t=i/10
            cmd=p.step(t,t,.7 if i<25 else 2,low=.3)
            if i==15:
                self.assertTrue(cmd.jump)
        self.assertEqual(cmd.phase,"exit")
        self.assertEqual(p.step(2.8,2.8,2,grounded=True), Swim("deck"))

    def test_pool_lost_or_bad_calibration(self):
        with self.assertRaises(ValueError):
            PoolLevels(deck=0)
        p=Pool()
        self.assertTrue(p.step(0,0,.7).swimming)
        self.assertEqual(p.step(.1,.5,.7), Swim("lost"))
        self.assertEqual(p.step(.6,.6,.7), Swim("lost"))

    def test_no_phantom_edge(self):
        p=Pool()
        for i in range(26):
            self.assertEqual(p.step(i/10,i/10,.7).phase,"swim")
        self.assertEqual(p.step(2.6,2.6,.7,.01).phase,"exit")

    def test_drone_pitch_is_not_altitude(self):
        a = (0,4,0,357,True)
        result=drone_segment([a,(.1,4,-13,3,True)])
        self.assertEqual(result["vertical_span"],0)
        self.assertEqual(result["turn"],6)
        for last in [(.4,4,0,3,True),(.1,4,0,3,False),(.1,4,0,125,True)]:
            with self.assertRaises(ValueError):
                drone_segment([a,last])
