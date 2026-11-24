"""Phase 3 rules, report and summaries against a seeded database."""
import datetime
import unittest

from netdash import store, survey
from netdash.adapters.base import AppUsage, Device, Flow

HOUR = 3600 * 1000
DAY = 24 * HOUR
MB = 1000 * 1000
NOW = 1000 * DAY + 5 * HOUR + 1234567
TOP = NOW // HOUR * HOUR
FIRST_SYNC = NOW - 10 * DAY
ROUTINE = frozenset({"Block Invalid Traffic"})


def usage(mac, app, start, up=0, down=0, category="Streaming"):
    return AppUsage(device_mac=mac, app_key="key-" + app, app=app, category=category,
                    bytes_up=up, bytes_down=down, start_ms=start, end_ms=start + HOUR)


def blocked(flow_id, mac, ts, policy, count=1):
    return Flow(flow_id=flow_id, ts_ms=ts, device_mac=mac, dest_ip="203.0.113.5",
                action="blocked", policy=policy, count=count)


class SeededTest(unittest.TestCase):
    """TV: 10 days of history, then a new app and an upload spike today.
    Laptop: 3 days of history, still learning, also uploads a lot.
    Phone: joined after the first sync."""

    def setUp(self):
        self.db = store.open_db(":memory:")
        self.addCleanup(self.db.close)
        db = self.db
        store.upsert_devices(db, [Device(mac="aa:01", name="TV", kind="Smart TV"),
                                  Device(mac="aa:03", name="Laptop")], FIRST_SYNC)
        store.upsert_devices(db, [Device(mac="aa:02", name="Phone", vendor="Apple",
                                         kind="iPhone")], NOW - HOUR)
        rows = []
        for hour in range(TOP - 10 * DAY, TOP, HOUR):
            rows.append(usage("aa:01", "Netflix", hour, up=1 * MB, down=10 * MB))
            store.mark_hour_synced(db, hour)
        rows.append(usage("aa:01", "Zoom", TOP - 2 * HOUR, up=300 * MB, down=5 * MB,
                          category="VoIP"))
        for hour in range(TOP - 3 * DAY, TOP, HOUR):
            rows.append(usage("aa:03", "Chrome", hour, up=1 * MB))
        rows.append(usage("aa:03", "Steam", TOP - HOUR, up=900 * MB))
        store.upsert_app_usage(db, rows, NOW)
        store.upsert_flows(db, [
            # Minutes before NOW, so on the same local day in any timezone.
            blocked("f1", "aa:01", NOW - 3 * 60000, "Block smart TV", count=2),
            blocked("f2", "aa:01", NOW - 2 * 60000, "Block smart TV"),
            blocked("f3", "aa:01", NOW - 1 * 60000, "Block Invalid Traffic"),
        ], NOW)
        self.added = survey.run(db, NOW, ROUTINE)
        self.flags = {(f["rule"], f["mac"], f["subject"]): f for f in survey.report(db, NOW)["recent"]}


class RulesTest(SeededTest):
    def test_exactly_the_expected_flags_are_raised(self):
        self.assertEqual(sorted(self.flags), [
            ("new_app", "aa:01", "key-Zoom"),
            ("new_device", "aa:02", "aa:02"),
            ("owner_block", "aa:01", "Block smart TV"),
            ("upload_spike", "aa:01", "upload"),
        ])
        self.assertEqual(self.added, 4)

    def test_running_the_rules_again_adds_nothing(self):
        self.assertEqual(survey.run(self.db, NOW + 1000, ROUTINE), 0)

    def test_a_device_present_at_the_first_sync_is_not_new(self):
        self.assertNotIn(("new_device", "aa:01", "aa:01"), self.flags)

    def test_a_new_device_names_its_vendor_and_kind(self):
        flag = self.flags[("new_device", "aa:02", "aa:02")]
        self.assertEqual((flag["title"], flag["detail"], flag["severity"]),
                         ("New device: Phone", "Apple, iPhone", "medium"))

    def test_a_device_still_learning_raises_no_app_or_upload_flag(self):
        self.assertFalse([key for key in self.flags if key[1] == "aa:03"])

    def test_a_new_app_names_the_device_and_the_app(self):
        flag = self.flags[("new_app", "aa:01", "key-Zoom")]
        self.assertEqual((flag["title"], flag["severity"], flag["event_ms"]),
                         ("TV used Zoom for the first time", "low", TOP - 2 * HOUR))

    def new_app_flags(self):
        survey.run(self.db, NOW, ROUTINE)
        return {f["subject"]: f for f in survey.report(self.db, NOW)["recent"] if f["rule"] == "new_app"}

    def test_a_touch_under_1_mb_is_not_use(self):
        store.upsert_app_usage(self.db, [usage("aa:01", "AppleTV", TOP - 3 * HOUR, up=448, down=520)], NOW)
        self.assertNotIn("key-AppleTV", self.new_app_flags())

    def test_first_use_is_the_first_hour_of_at_least_1_mb(self):
        store.upsert_app_usage(self.db, [usage("aa:01", "AppleTV", TOP - 3 * HOUR, up=448, down=520),
                                         usage("aa:01", "AppleTV", TOP - HOUR, down=1 * MB)], NOW)
        self.assertEqual(self.new_app_flags()["key-AppleTV"]["event_ms"], TOP - HOUR)

    def test_an_upload_spike_states_the_amount_and_the_usual(self):
        flag = self.flags[("upload_spike", "aa:01", "upload")]
        self.assertEqual(flag["severity"], "high")
        self.assertEqual(flag["day"], survey.day_of(TOP - 2 * HOUR).isoformat())
        self.assertIn("Usual is 24 MB a day", flag["detail"])

    def test_an_owner_rule_hit_counts_the_blocks_and_ignores_routine_ones(self):
        flag = self.flags[("owner_block", "aa:01", "Block smart TV")]
        self.assertEqual(flag["title"], "TV was blocked by your rule Block smart TV")
        self.assertTrue(flag["detail"].startswith("3 times"))

    def test_upload_on_a_normal_day_raises_nothing(self):
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        store.upsert_devices(db, [Device(mac="aa:01", name="TV")], FIRST_SYNC)
        store.upsert_app_usage(db, [usage("aa:01", "Netflix", hour, up=1 * MB)
                                    for hour in range(TOP - 10 * DAY, TOP, HOUR)], NOW)
        self.assertEqual(survey.run(db, NOW, ROUTINE), 0)

    def test_upload_under_5_percent_of_the_download_is_not_a_spike(self):
        # Streaming 10 GB sends back about 2% as acknowledgements.
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        store.upsert_devices(db, [Device(mac="aa:01", name="TV")], FIRST_SYNC)
        rows = [usage("aa:01", "Netflix", hour, up=1 * MB, down=10 * MB)
                for hour in range(TOP - 10 * DAY, TOP, HOUR)]
        rows.append(usage("aa:01", "Stream", TOP - 2 * HOUR, up=300 * MB, down=10000 * MB))
        store.upsert_app_usage(db, rows, NOW)
        survey.run(db, NOW, ROUTINE)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM flags WHERE rule = 'upload_spike'")
                         .fetchone()[0], 0)

    def test_a_day_with_only_some_hours_read_is_not_a_baseline_day(self):
        # Ten days with one hour read each: no complete day, no baseline.
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        store.upsert_devices(db, [Device(mac="aa:01", name="TV")], FIRST_SYNC)
        hours = [TOP - n * DAY - 3 * HOUR for n in range(1, 11)]
        store.upsert_app_usage(db, [usage("aa:01", "Netflix", h, up=1 * MB) for h in hours]
                               + [usage("aa:01", "Netflix", TOP - HOUR, up=120 * MB)], NOW)
        for hour in hours:
            store.mark_hour_synced(db, hour)
        self.assertEqual(survey.run(db, NOW, ROUTINE), 0)

    def test_an_earlier_first_use_found_later_keeps_one_flag_per_app(self):
        store.upsert_app_usage(self.db, [usage("aa:01", "Zoom", TOP - 2 * DAY, up=1 * MB)], NOW)
        survey.run(self.db, NOW + 1000, ROUTINE)
        rows = self.db.execute("SELECT event_ms FROM flags WHERE rule = 'new_app' "
                               "AND mac = 'aa:01' AND subject = 'key-Zoom'").fetchall()
        self.assertEqual(rows, [(TOP - 2 * DAY,)])

    def test_an_owner_rule_count_keeps_every_block_of_its_day(self):
        # Two blocks on the oldest day of the week, one before the
        # rolling 7 day cutoff and one after it.
        start = survey._midnight_ms(survey.day_of(NOW - 7 * DAY))
        store.upsert_flows(self.db, [
            blocked("old1", "aa:01", start + 60000, "Block smart TV"),
            blocked("old2", "aa:01", NOW - 7 * DAY + 60000, "Block smart TV")], NOW)
        survey.run(self.db, NOW, ROUTINE)
        detail = self.db.execute(
            "SELECT detail FROM flags WHERE rule = 'owner_block' AND day = ?",
            (survey.day_of(start).isoformat(),)).fetchone()[0]
        self.assertTrue(detail.startswith("2 times"), detail)

    def test_days_without_data_do_not_count_as_quiet_days(self):
        # Only two known days before today: too few to know what is usual.
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        store.upsert_devices(db, [Device(mac="aa:01", name="TV")], FIRST_SYNC)
        start = TOP - 10 * DAY
        store.upsert_app_usage(db, [usage("aa:01", "Netflix", start, up=1 * MB),
                                    usage("aa:01", "Netflix", TOP - 2 * DAY, up=1 * MB),
                                    usage("aa:01", "Netflix", TOP - HOUR, up=500 * MB)], NOW)
        self.assertEqual(survey.run(db, NOW, ROUTINE), 0)


class ReportTest(SeededTest):
    def test_the_first_report_shows_every_flag_most_severe_first(self):
        report = survey.report(self.db, NOW)
        self.assertIsNone(report["since_ms"])
        self.assertEqual([f["rule"] for f in report["new"]],
                         ["upload_spike", "owner_block", "new_device", "new_app"])

    def see(self, at_ms):
        survey.mark_seen(self.db, survey.report(self.db, at_ms)["receipt"], at_ms)

    def test_a_seen_report_is_not_shown_again(self):
        self.see(NOW)
        report = survey.report(self.db, NOW + 1000)
        self.assertEqual((report["since_ms"], report["new"]), (NOW, []))
        self.assertEqual(len(report["recent"]), 4)

    def test_a_late_flag_about_an_earlier_event_is_still_new(self):
        self.see(NOW)
        store.upsert_devices(self.db, [Device(mac="aa:04", name="Watch")], NOW + 5000)
        survey.run(self.db, NOW + 5000, ROUTINE)
        new = survey.report(self.db, NOW + 6000)["new"]
        self.assertEqual([f["mac"] for f in new], ["aa:04"])

    def test_a_flag_stored_after_the_report_is_new_whatever_its_clock_says(self):
        # Another process, or a clock set back, stores a flag with an
        # older time after the page took its report.
        receipt = survey.report(self.db, NOW)["receipt"]
        store.upsert_flag(self.db, dict(rule="new_device", mac="aa:05", subject="aa:05",
                                        day="", severity="medium", title="New device: X",
                                        detail="", event_ms=NOW - DAY), NOW - DAY)
        survey.mark_seen(self.db, receipt, NOW)
        self.assertEqual([f["mac"] for f in survey.report(self.db, NOW)["new"]], ["aa:05"])

    def test_seen_never_moves_back(self):
        self.see(NOW)
        survey.mark_seen(self.db, 0, NOW + DAY)
        report = survey.report(self.db, NOW + DAY)
        self.assertEqual((report["since_ms"], report["new"]), (NOW, []))

    def test_looking_again_with_nothing_new_moves_the_time(self):
        self.see(NOW)
        self.see(NOW + DAY)
        self.assertEqual(survey.report(self.db, NOW + 2 * DAY)["since_ms"], NOW + DAY)

    def test_a_flag_names_its_device(self):
        flag = survey.report(self.db, NOW)["new"][0]
        self.assertEqual(flag["device"], "TV")


class SummaryTest(SeededTest):
    def setUp(self):
        super().setUp()
        report = survey.report(self.db, NOW)
        self.texts = {s["mac"]: s["text"] for s in report["summaries"]}

    def test_a_busy_device_names_its_main_apps_traffic_and_news(self):
        self.assertEqual(self.texts["aa:01"],
                         "TV used 2 applications, mostly Zoom and Netflix. "
                         "245 MB down, 324 MB up. 3 new flags since you last looked.")

    def test_a_device_without_news(self):
        survey.mark_seen(self.db, survey.report(self.db, NOW)["receipt"], NOW)
        texts = {s["mac"]: s["text"] for s in survey.report(self.db, NOW)["summaries"]}
        self.assertEqual(texts["aa:03"],
                         "Laptop used 2 applications, mostly Steam and Chrome. "
                         "0 down, 924 MB up. Nothing new.")

    def test_a_new_device_without_traffic_is_still_mentioned(self):
        self.assertEqual(self.texts["aa:02"],
                         "Phone had no traffic in the last 24 hours. "
                         "1 new flag since you last looked.")

    def test_with_no_hour_read_a_summary_says_no_data_not_no_traffic(self):
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        store.upsert_devices(db, [Device(mac="aa:01", name="TV")], FIRST_SYNC)
        store.upsert_devices(db, [Device(mac="aa:02", name="Phone")], NOW)
        survey.run(db, NOW, ROUTINE)
        texts = [s["text"] for s in survey.report(db, NOW)["summaries"]]
        self.assertEqual(texts, ["Phone: no data for the last 24 hours. "
                                 "1 new flag since you last looked."])

    def test_with_some_hours_read_a_quiet_summary_says_how_many(self):
        db = store.open_db(":memory:")
        self.addCleanup(db.close)
        store.upsert_devices(db, [Device(mac="aa:01", name="TV")], FIRST_SYNC)
        store.upsert_devices(db, [Device(mac="aa:02", name="Phone")], NOW)
        store.mark_hour_synced(db, TOP - HOUR)
        survey.run(db, NOW, ROUTINE)
        texts = [s["text"] for s in survey.report(db, NOW)["summaries"]]
        self.assertEqual(texts, ["Phone had no traffic. Data covers 1 of the last 24 hours. "
                                 "1 new flag since you last looked."])

    def test_summaries_are_ordered_busiest_first(self):
        report = survey.report(self.db, NOW)
        self.assertEqual([s["mac"] for s in report["summaries"]], ["aa:03", "aa:01", "aa:02"])


class DayTest(unittest.TestCase):
    def test_a_day_is_the_local_calendar_day(self):
        self.assertEqual(survey.day_of(NOW), datetime.date.fromtimestamp(NOW / 1000))


if __name__ == "__main__":
    unittest.main()
