import copy
from datetime import date, datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

import close_signal as close
import main
from timing import Bar, episode_starts, observe, stressed


def series():
    return [Bar(date(2026,1,1)+timedelta(days=i),100.,20.,0.02) for i in range(200)]


class SignalTests(TestCase):
    def test_limits(self):
        self.assertFalse(stressed(30.,0.01))
        self.assertTrue(stressed(30.01,0.01))
        self.assertTrue(stressed(18.,-0.05))
        self.assertFalse(stressed(18.,-0.049))
        self.assertTrue(stressed(40.,None))

    def test_cooldown(self):
        flags = [1,1,0,1,0,0,0,0,0,0,1,1,0]
        self.assertEqual([i for i,v in enumerate(episode_starts(flags)) if v],[0,10])
        self.assertEqual(sum(episode_starts([True]*50)),1)

    def test_observation_length(self):
        b = series()
        with self.assertRaises(ValueError):
            observe(b[:-1])
        with self.assertRaises(ValueError):
            observe([*b[:-1],b[-2]])
        with self.assertRaises(ValueError):
            close.decide([*b[:-1],Bar(b[-1].day,80.,29.,None)])

    def test_exit_without_double_exposure(self):
        b = series()
        self.assertEqual(close.decide(b)[1:],("cash",0))
        b[-1] = Bar(b[-1].day,88.,24.,-0.07)
        for i in range(5):
            self.assertEqual(close.decide(b)[1:],("bounce",5-i))
            b.append(Bar(b[-1].day+timedelta(days=1),87.,28.,0.01))
        self.assertEqual(close.decide(b)[1:],("cash",0))
        b[-1] = Bar(b[-1].day,111.,18.,0.01)
        self.assertEqual(close.decide(b)[1:],("trend",0))

    def test_monthly_roll_and_holidays(self):
        self.assertEqual(close.contracts(date(2026,11,6)),
                         [date(2026,11,18),date(2026,12,16)])
        self.assertEqual(close.contracts(date(2026,11,18))[0],date(2026,12,16))
        self.assertEqual(close.expiry(2025,3),date(2025,3,18))
        self.assertEqual(close.expiry(2024,6),date(2024,6,18))
        self.assertEqual(close.expiry(2026,5),date(2026,5,19))
        self.assertEqual(close.contracts(date(2026,12,31))[0],date(2027,1,20))

    def test_date_gate(self):
        for hour,d in ((6,5),(7,6)):
            now=datetime(2026,11,7,hour,tzinfo=close.BJ)
            self.assertEqual(close.completed_day(now),date(2026,11,d))


class MonitorTests(TestCase):
    def setUp(self):
        isolate = patch.dict("os.environ", {"VIX_COPY_TO":""})
        isolate.start()
        self.addCleanup(isolate.stop)
        self.cfg=copy.deepcopy(main.DEFAULT_CONFIG)
        self.state={"alert":{"was_above":True,"last_date":"2026-11-06","count":1}}
        self.now=datetime(2026,11,7,8,tzinfo=close.BJ)
        self.quotes={"^VIX":dict(price=32.,change=1.,change_pct=3.,source="fixture")}

    def run_at(self,h,dry=False):
        def save(v):
            self.state=copy.deepcopy(v)
        with patch.object(main,"now_bj",return_value=self.now.replace(hour=h)), \
                patch.object(main,"load_state",side_effect=lambda:copy.deepcopy(self.state)), \
                patch.object(main,"save_state",side_effect=save) as write, \
                patch.object(main.fetcher,"fetch_all",return_value=self.quotes), \
                patch.object(main,"deliver",return_value=True) as send, \
                patch.object(close,"read_bars") as load:
            main.check_once(self.cfg,dry)
            load.assert_not_called()
            if dry:
                write.assert_not_called()
            return send.call_count

    def test_daily_push_cannot_be_consumed_before_nine(self):
        self.assertEqual(self.run_at(8),0)
        self.assertEqual(self.state["alert"]["last_date"],"2026-11-06")
        self.assertEqual(self.run_at(9,dry=True),1)
        self.assertEqual(self.run_at(9),1)
        self.assertEqual(self.run_at(12),0)

    def test_missing_vix_is_not_a_recovery(self):
        self.cfg["alert"]["notify_recover"]=True
        self.quotes={"^NDX":{}}
        self.assertEqual(self.run_at(10),0)
        self.assertTrue(self.state["alert"]["was_above"])
        self.assertEqual(self.state["fetch_fail_streak"],1)

    def test_separate_strategy_no_stale_or_duplicate_push(self):
        self.cfg["timing_enabled"]=True
        b=series()
        with patch.object(close,"read_bars",return_value=b), patch.object(main,"deliver") as send:
            self.assertFalse(main.check_timing(self.cfg,self.state,self.now,False))
            b[-1]=Bar(date(2026,11,6),95.,25.,-.0675)
            send.return_value=False
            self.assertFalse(main.check_timing(self.cfg,self.state,self.now,False))
            self.assertNotIn("timing",self.state)
            send.return_value=True
            self.assertTrue(main.check_timing(self.cfg,self.state,self.now,False))
            self.assertFalse(main.check_timing(self.cfg,self.state,self.now,False))
            self.assertEqual(send.call_count,2)
            self.assertEqual(self.state["alert"]["count"],1)

    def test_no_copy_on_dry_run_test_or_failed_primary(self):
        with patch.object(main,"deliver",return_value=True) as send, \
                patch.object(main.notifier,"report_copy") as copy_report:
            main.deliver_report(self.cfg,"t","m","text",dry=True)
            send.return_value=False
            main.deliver_report(self.cfg,"t","m","text")
            copy_report.assert_not_called()
            send.return_value=True
            with patch.object(main.fetcher,"fetch_all",return_value=self.quotes):
                main.cmd_test(self.cfg, type("Args",(),dict(force=True,dry=False))())
            copy_report.assert_not_called()
            main.deliver_report(self.cfg,"t","m","text")
            copy_report.assert_called_once_with("t","text")

    def test_private_recipient_and_isolated_mail_failure(self):
        env = dict(VIX_COPY_TO="reader@example.org", VIX_COPY_HOST="example.org",
                   VIX_COPY_USER="sender@example.org", VIX_COPY_PASS="test-value")
        with patch.dict("os.environ",env), patch.object(main.notifier,"_send_email") as mail:
            self.assertTrue(main.notifier.report_copy("title","payload"))
            self.assertEqual(mail.call_args.args[0]["to"],["reader@example.org"])
            mail.side_effect=RuntimeError("private-data")
            with self.assertLogs("vix",level="WARNING") as result:
                self.assertFalse(main.notifier.report_copy("title","payload"))
            self.assertNotIn("private-data",str(result.output))

    def test_real_timing_demo_is_one_message_without_state_or_copy(self):
        for channel in ("serverchan", "pushplus", "email"):
            self.cfg["push"][channel]["enabled"] = True
        with patch.object(close,"read_bars",return_value=series()), \
                patch.object(main.fetcher,"fetch_all",return_value=self.quotes), \
                patch.object(main,"deliver",return_value=True) as send, \
                patch.object(main.notifier,"report_copy") as copy_report, \
                patch.object(main,"save_state") as write:
            main.cmd_test(self.cfg,type("Args",(),dict(timing=True,dry=False))())
            self.assertEqual(send.call_count,1)
            self.assertEqual(main.notifier.enabled_channels(send.call_args.args[0]["push"]), ["serverchan"])
            self.assertTrue(self.cfg["push"]["email"]["enabled"])
            self.assertIn("【测试】",send.call_args.args[1])
            self.assertIn("等待",send.call_args.args[1])
            self.assertNotIn("已突破",send.call_args.args[1])
            copy_report.assert_not_called()
            write.assert_not_called()
