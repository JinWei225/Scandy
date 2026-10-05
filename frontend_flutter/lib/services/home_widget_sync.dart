import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:home_widget/home_widget.dart';
import 'package:intl/intl.dart';

import '../l10n/app_localizations.dart';
import '../models/month_summary.dart';
import '../util/formatting.dart';

/// Feeds the "Safe to spend" widgets on the Android home screen.
///
/// A widget is drawn by the launcher, not by Flutter, so it cannot run any of
/// the app's code. Everything it shows is worked out here and left in
/// SharedPreferences as finished text, already in the app's language and
/// already formatted the way the app formats money -- one JSON object under
/// [_summaryKey], so a refresh is one disk write. The Kotlin side
/// (`android/.../widget/SafeToSpendWidget.kt`) only picks strings out and
/// lays them out. Translations and the month arithmetic live in one place.
///
/// The widget never asks the server for anything, so it is only as fresh as
/// the last time the app loaded. Two things keep that honest: it prints when
/// that was, and once the month it describes is over it stops showing figures
/// at all and asks for the app to be opened.
class HomeWidgetSync {
  const HomeWidgetSync();

  /// Home-screen widgets exist on Android only. The web build has none, and
  /// Scandy has no iOS widget.
  static bool get isSupported =>
      !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  /// The provider classes declared in AndroidManifest.xml, small then medium.
  static const _providers = [
    'com.jinwei.scandy.widget.SafeToSpendSmallWidget',
    'com.jinwei.scandy.widget.SafeToSpendMediumWidget',
  ];

  /// What the widget's Scan button opens the app with. AppShell answers it
  /// by going straight to the camera-or-gallery sheet.
  static const scanHost = 'scan';

  /// Shared with the Kotlin side, which flips it from the eye on the widget.
  static const hideAmountsKey = 'hide_amounts';

  /// The whole of [payload], as JSON. Absent when nobody is signed in.
  static const _summaryKey = 'summary';

  /// Kept apart from the summary so that it outlives a sign-out: it is what
  /// the widget says once the figures are gone, and it should still be in
  /// the app's language rather than the phone's.
  static const _signedOutKey = 'label_signed_out';

  /// The widget's contents for [summary], as of [now].
  ///
  /// The daily allowance changes every day whether or not the app is opened,
  /// so rather than one line for today there is one per remaining day of the
  /// month — `per_day_6` … `per_day_30` — and the widget reads the one for the
  /// day it is drawn on. `days_left_N` is the same line without the amount,
  /// for when amounts are hidden.
  ///
  /// Kept free of plugin calls so that tests can check it as plain data.
  static Map<String, Object> payload({
    required MonthSummary summary,
    required DateTime now,
    required DateTime syncedAt,
    required L l,
    required String localeTag,
  }) {
    final dates = ScandyDates(l, localeTag);
    final lastDay = DateTime(now.year, now.month + 1, 0).day;
    final safeCents = summary.safeToSpendCents;

    String perDayOn(int day) {
      final daysLeft = lastDay - day;
      if (safeCents < 0) return l.overspentCaption;
      if (daysLeft <= 0) return l.widgetLastDay;
      return l.widgetPerDay(
        formatRinggit(safeCents / 100 / daysLeft),
        l.daysLeft(daysLeft),
      );
    }

    String daysLeftOn(int day) {
      final daysLeft = lastDay - day;
      return daysLeft <= 0 ? l.widgetLastDay : l.daysLeft(daysLeft);
    }

    return {
      // Compared against the phone's own clock by the widget. Not the
      // month name, which would be translated.
      'month': '${now.year}-${now.month.toString().padLeft(2, '0')}',
      'eyebrow':
          '${l.safeToSpend} · ${dates.shortMonth(now)}'.toUpperCase(),
      'safe': formatRinggit(safeCents / 100),
      'overspent': summary.isOverspent,
      for (var day = now.day; day <= lastDay; day++) ...{
        'per_day_$day': perDayOn(day),
        'days_left_$day': daysLeftOn(day),
      },
      'label_in': l.statIn.toUpperCase(),
      'label_spent': l.statSpent.toUpperCase(),
      'label_due': l.statDue.toUpperCase(),
      'in': formatBare(summary.moneyInCents / 100),
      'spent': formatBare(summary.spentCents / 100),
      'due': formatBare(summary.recurringDueCents / 100),
      // The bar, in thousandths: red up to spent, peach on to spent + due,
      // track after that. The same fractions as the card's three segments,
      // drawn as two ProgressBars one on top of the other.
      'spent_permille': (summary.spentFraction * 1000).round(),
      'committed_permille':
          ((summary.spentFraction + summary.recurringFraction) * 1000)
              .round(),
      'label_balance': l.widgetBalance.toUpperCase(),
      'balance': formatBare(summary.totalBalance),
      'updated': l.widgetUpdated(
        '${dates.dayMonth(syncedAt)} ${DateFormat.Hm(localeTag).format(syncedAt)}',
      ),
      'label_stale': l.widgetStale,
      _signedOutKey: l.widgetSignedOut,
      'label_scan': l.widgetScan,
      'label_hide': l.widgetHideAmounts,
      'label_show': l.widgetShowAmounts,
    };
  }

  /// Writes run one after another, never interleaved. A publish still in
  /// flight when the person signs out would otherwise be able to land after
  /// the clear, and put their figures back on the home screen.
  static Future<void> _queue = Future.value();

  static Future<void> _serially(Future<void> Function() write) =>
      _queue = _queue.then((_) => write());

  /// Writes [data] and redraws every widget on the home screen.
  ///
  /// Failures are logged and swallowed, as with SnapshotCache: a widget that
  /// could not be updated is out of date, which it already says it might be.
  Future<void> publish(Map<String, Object> data) async {
    if (!isSupported) return;
    await _serially(() => _publish(data));
  }

  Future<void> _publish(Map<String, Object> data) async {
    try {
      await HomeWidget.saveWidgetData<String>(_summaryKey, jsonEncode(data));
      final signedOut = data[_signedOutKey];
      if (signedOut is String) {
        await HomeWidget.saveWidgetData<String>(_signedOutKey, signedOut);
      }
      await _redraw();
    } catch (e) {
      debugPrint('Home-screen widget not updated: $e');
    }
  }

  /// On sign-out: the widget sits on the home screen of a phone someone else
  /// may sign in to next, so the figures go and it asks for a sign-in.
  Future<void> clear() async {
    if (!isSupported) return;
    await _serially(_clear);
  }

  Future<void> _clear() async {
    try {
      await HomeWidget.saveWidgetData<String>(_summaryKey, null);
      await _redraw();
    } catch (e) {
      debugPrint('Home-screen widget not cleared: $e');
    }
  }

  Future<bool> hideAmounts() async {
    if (!isSupported) return false;
    try {
      return await HomeWidget.getWidgetData<bool>(hideAmountsKey) ?? false;
    } catch (_) {
      return false;
    }
  }

  Future<void> setHideAmounts(bool hide) async {
    if (!isSupported) return;
    await _serially(() => _setHideAmounts(hide));
  }

  Future<void> _setHideAmounts(bool hide) async {
    try {
      await HomeWidget.saveWidgetData<bool>(hideAmountsKey, hide);
      await _redraw();
    } catch (e) {
      debugPrint('Home-screen widget setting not saved: $e');
    }
  }

  Future<void> _redraw() async {
    for (final provider in _providers) {
      await HomeWidget.updateWidget(qualifiedAndroidName: provider);
    }
  }
}
