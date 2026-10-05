// What the home-screen widget is handed. The Kotlin side only picks strings
// out of this, so every figure and sentence the widget can show is decided
// here — and checked here, since nothing on the Android side runs in CI.
import 'dart:convert';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:intl/date_symbol_data_local.dart';
import 'package:scandy/l10n/l10n.dart';
import 'package:scandy/models/month_summary.dart';
import 'package:scandy/services/home_widget_sync.dart';

void main() {
  late L en;
  late L zh;
  setUpAll(() async {
    await initializeDateFormatting('en');
    await initializeDateFormatting('zh');
    en = await L.delegate.load(const Locale('en'));
    zh = await L.delegate.load(const Locale('zh'));
  });

  // The design's own month: 6 September 2026, safe to spend 1,666.70.
  final now = DateTime(2026, 9, 6, 21, 4);
  final syncedAt = DateTime(2026, 9, 6, 14, 22);
  const handoff = MonthSummary(
    moneyInCents: 485000,
    spentCents: 291440,
    recurringDueCents: 26890,
    daysLeft: 24,
    totalBalance: 8412.55,
    accountCount: 2,
  );

  Map<String, Object> payload(
    MonthSummary summary, {
    DateTime? at,
    L? l,
    String locale = 'en',
  }) =>
      HomeWidgetSync.payload(
        summary: summary,
        now: at ?? now,
        syncedAt: syncedAt,
        l: l ?? en,
        localeTag: locale,
      );

  test('carries the card\'s figures, formatted as the card formats them', () {
    final data = payload(handoff);

    expect(data['month'], '2026-09');
    expect(data['eyebrow'], 'SAFE TO SPEND · SEP');
    expect(data['safe'], 'RM 1,666.70');
    expect(data['overspent'], false);
    expect(data['in'], '4,850.00');
    expect(data['spent'], '2,914.40');
    expect(data['due'], '268.90');
    expect(data['balance'], '8,412.55');
    expect(data['updated'], 'Updated 6 Sep 14:22');
    // 60% spent, then 6% still due: the card's bar, in thousandths.
    expect(data['spent_permille'], 601);
    expect(data['committed_permille'], 656);
  });

  test('has a daily line for every day left in the month, and no others', () {
    final data = payload(handoff);

    expect(data['per_day_6'], 'RM 69.45 a day · 24 days left');
    expect(data['days_left_6'], '24 days left');
    // The same money spread over fewer days, without the app being opened.
    expect(data['per_day_29'], 'RM 1,666.70 a day · 1 day left');
    expect(data['per_day_30'], 'Last day of the month');
    expect(data['days_left_30'], 'Last day of the month');

    expect(data.containsKey('per_day_5'), isFalse);
    expect(data.containsKey('per_day_31'), isFalse, reason: 'September has 30');
  });

  test('an outrun month says so rather than offering a negative allowance', () {
    const outrun = MonthSummary(
      moneyInCents: 0,
      spentCents: 12000,
      recurringDueCents: 0,
      daysLeft: 24,
      totalBalance: 0,
      accountCount: 1,
    );
    final data = payload(outrun);

    expect(data['overspent'], true);
    expect(data['safe'], 'RM -120.00');
    expect(data['per_day_6'], en.overspentCaption);
    // Hidden amounts still show how far through the month it is.
    expect(data['days_left_6'], '24 days left');
  });

  test('is written in the app\'s language, not the phone\'s', () {
    final data = payload(handoff, l: zh, locale: 'zh');

    expect(data['eyebrow'], '可支配余额 · 9月');
    expect(data['per_day_6'], '每天 RM 69.45 · 还剩 24 天');
    expect(data['updated'], '更新于 9月6日 14:22');
    expect(data['label_signed_out'], '登录 Scandy 查看本月概况');
    // Money is written the same way in either language.
    expect(data['safe'], 'RM 1,666.70');
  });

  test('survives the trip through JSON that the widget reads it from', () {
    final data = payload(handoff);
    expect(jsonDecode(jsonEncode(data)), data);
  });
}
