import json
import unittest
from unittest.mock import Mock

from netdash import analysis, store
from netdash.adapters.base import AppUsage, Device, Flow
from netdash.survey import HOUR, day_of


def flag(db, rule, subject, event, day=""):
    store.upsert_flag(db, dict(rule=rule, mac="aa:aa", subject=subject, day=day,
                               severity="medium", title="Flagged TV", detail="Details",
                               event_ms=event), event + HOUR)
    return store.latest_flag(db)


def answer(evidence):
    return dict(summary="Summary", observations=[dict(text="Observation", evidence=[evidence])],
                possible_explanations=[], unknowns=["Why it happened"], next_checks=["Ask the owner"])


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        self.start = 495000 * HOUR
        self.end = self.start + HOUR

    def usage(self, mac, key, start, up):
        store.upsert_app_usage(self.db, [AppUsage(mac, key, key, "Media", bytes_up=up,
                                                bytes_down=2000, start_ms=start,
                                                end_ms=start + HOUR)], self.end)

    def test_new_app_case_uses_only_the_flagged_device_app_and_hour(self):
        self.usage("aa:aa", "video", self.start, 100)
        self.usage("aa:aa", "other", self.start, 200)
        self.usage("bb:bb", "video", self.start, 300)
        self.usage("aa:aa", "video", self.end, 400)
        seq = flag(self.db, "new_app", "video", self.start)
        usage = analysis.build_case(self.db, seq)["app_usage"]
        self.assertEqual((usage["application"], usage["bytes_up"], usage["bytes_down"]),
                         ("video", 100, 2000))

    def test_upload_spike_case_says_how_much_of_the_day_is_known(self):
        self.usage("aa:aa", "video", self.start, 100)
        self.usage("aa:aa", "backup", self.start, 500)
        self.usage("bb:bb", "other", self.start, 300)
        seq = flag(self.db, "upload_spike", "upload", self.start, day_of(self.start).isoformat())
        usage = analysis.build_case(self.db, seq)["app_usage"]
        self.assertEqual((usage["bytes_up"], usage["bytes_down"], usage["known_hours"]),
                         (600, 4000, 1))
        self.assertEqual(usage["top_upload_apps"][0], {"application": "backup", "bytes_up": 500})

    def test_owner_block_case_uses_only_matching_blocked_counts_and_day(self):
        for n, mac, policy, action, start, count in (
                (1, "aa:aa", "Owner rule", "blocked", self.start, 7),
                (2, "aa:aa", "Owner rule", "blocked", self.start + 1, 2),
                (3, "aa:aa", "Other rule", "blocked", self.start, 60),
                (4, "aa:aa", "Owner rule", "allowed", self.start, 60),
                (5, "bb:bb", "Owner rule", "blocked", self.start, 60),
                (6, "aa:aa", "Owner rule", "blocked", self.start - 25 * HOUR, 60)):
            store.upsert_flows(self.db, [Flow(flow_id=str(n), ts_ms=start, device_mac=mac,
                                             policy=policy, action=action, count=count)], self.end)
        seq = flag(self.db, "owner_block", "Owner rule", self.start, day_of(self.start).isoformat())
        blocks = analysis.build_case(self.db, seq)["blocked_flows"]
        self.assertEqual((blocks["records"], blocks["hits"]), (2, 9))

    def test_invalid_reference_is_retried_and_only_valid_answer_is_reused(self):
        seq = flag(self.db, "new_device", "aa:aa", self.start)
        client = Mock(model="local:latest")
        client.chat.side_effect = [json.dumps(answer("other_device")), json.dumps(answer("flag"))]
        self.assertEqual(analysis.analyze(self.db, seq, client)["answer"], answer("flag"))
        self.assertEqual(analysis.analyze(self.db, seq, client)["model"], "local:latest")
        self.assertEqual(client.chat.call_count, 2)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM analyses").fetchone()[0], 1)

    def test_a_failed_analysis_can_be_run_again_without_reusing_invalid_text(self):
        seq = flag(self.db, "new_device", "aa:aa", self.start)
        client = Mock(model="local:latest")
        client.chat.return_value = json.dumps(answer("other_device"))
        with self.assertRaises(analysis.InvalidAnswer):
            analysis.analyze(self.db, seq, client)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM analyses").fetchone()[0], 0)
        client.chat.return_value = json.dumps(answer("flag"))
        self.assertEqual(analysis.analyze(self.db, seq, client)["answer"], answer("flag"))
        self.assertEqual(client.chat.call_count, 3)

    def test_updated_evidence_does_not_reuse_an_old_answer(self):
        store.upsert_devices(self.db, [Device(mac="aa:aa", name="TV")], self.start)
        seq = flag(self.db, "new_device", "aa:aa", self.start)
        client = Mock(model="local:latest")
        client.chat.return_value = json.dumps(answer("device"))
        self.assertEqual(analysis.analyze(self.db, seq, client)["evidence"]["device"]["name"], "TV")
        store.upsert_devices(self.db, [Device(mac="aa:aa", name="Living room TV")], self.end)
        result = analysis.analyze(self.db, seq, client)
        self.assertEqual(result["evidence"]["device"]["name"], "Living room TV")
        self.assertEqual(client.chat.call_count, 2)


class OllamaTest(unittest.TestCase):
    def test_an_explicit_cloud_model_never_contacts_ollama(self):
        for name in ("model:cloud", "model:latest-cloud"):
            client = analysis.Ollama(name)
            client._request = Mock()
            with self.assertRaises(analysis.OllamaUnavailable):
                client.check_local()
            client._request.assert_not_called()

    def test_chat_switches_model_thinking_off(self):
        # A thinking model otherwise spends minutes reasoning and never
        # writes the answer before the timeout.
        client = analysis.Ollama("model:latest")
        client._request = Mock(return_value={"message": {"content": "{}"}})
        client.chat([{"role": "user", "content": "case"}], {"type": "object"})
        path, payload = client._request.call_args.args
        self.assertEqual(path, "/api/chat")
        self.assertIs(payload["think"], False)

    def test_remote_model_metadata_refuses_the_case_before_chat(self):
        client = analysis.Ollama("model:latest")
        client._request = Mock(return_value={"remote_host": "https://example.test",
                                              "model_info": {"size": 1}})
        with self.assertRaises(analysis.OllamaUnavailable):
            client.check_local()
        client._request.assert_called_once_with("/api/show", {"model": "model:latest"})
