import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import '../../l10n/l10n.dart';
import '../../services/home_widget_sync.dart';
import '../../state/app_state.dart';

/// Keeps the home-screen widget in step with the ledger on screen.
///
/// A widget in the tree rather than a listener on AppState because the
/// widget's text is in the app's language, and only a BuildContext knows
/// which one that is. Changing language reaches here the same way new figures
/// do, and both republish.
///
/// Nothing is sent until the server has answered at least once
/// ([AppState.syncedAt]): a cached snapshot is fine to look at inside the app,
/// but stamped "Updated" on the home screen it would claim a freshness it does
/// not have.
class HomeWidgetBridge extends StatefulWidget {
  const HomeWidgetBridge({
    super.key,
    required this.child,
    this.sync = const HomeWidgetSync(),
  });

  final Widget child;
  final HomeWidgetSync sync;

  @override
  State<HomeWidgetBridge> createState() => _HomeWidgetBridgeState();
}

class _HomeWidgetBridgeState extends State<HomeWidgetBridge>
    with WidgetsBindingObserver {
  Map<String, Object>? _published;

  // What the last didChangeDependencies saw. Lookups like these belong in the
  // dependency pass, not in a lifecycle callback, so a resume reuses them.
  late AppState _state;
  late L _l;
  late String _localeTag;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _state = Provider.of<AppState>(context);
    _l = context.l;
    _localeTag = Localizations.localeOf(context).toLanguageTag();
    _publish();
  }

  /// Coming back to an app left open overnight, or across the end of a month,
  /// changes what the widget should say without anything in the ledger
  /// changing.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _publish();
  }

  void _publish() {
    if (!HomeWidgetSync.isSupported) return;
    final syncedAt = _state.syncedAt;
    if (syncedAt == null) return;

    final now = DateTime.now();
    final data = HomeWidgetSync.payload(
      summary: _state.summaryFor(now),
      now: now,
      syncedAt: syncedAt,
      l: _l,
      localeTag: _localeTag,
    );
    // AppState notifies for much more than the month's figures -- every
    // category edit, every optimistic delete. Only a change to what the
    // widget actually shows is worth a disk write and a redraw.
    if (_published != null && mapEquals(_published, data)) return;
    _published = data;
    widget.sync.publish(data);
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
