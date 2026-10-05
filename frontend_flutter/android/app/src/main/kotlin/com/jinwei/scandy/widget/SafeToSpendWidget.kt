package com.jinwei.scandy.widget

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.net.Uri
import android.view.View
import android.widget.RemoteViews
import com.jinwei.scandy.MainActivity
import com.jinwei.scandy.R
import es.antonborri.home_widget.HomeWidgetLaunchIntent
import es.antonborri.home_widget.HomeWidgetPlugin
import es.antonborri.home_widget.HomeWidgetProvider
import org.json.JSONObject
import java.util.Calendar
import java.util.Locale

/**
 * The "Safe to spend" widgets on the home screen, small and medium.
 *
 * Everything shown here was written by the app, already translated and
 * formatted, by lib/services/home_widget_sync.dart, as one JSON object. This
 * class decides only which of it applies today:
 *
 *  - no summary: nobody is signed in, so ask for a sign-in;
 *  - a summary for an earlier month: those figures are over, so ask for the
 *    app to be opened instead of showing them;
 *  - otherwise the figures, with the daily line for today's date picked from
 *    the one-per-day lines the app left.
 *
 * The eye flips [HIDE_AMOUNTS] here, without starting the app; Settings in
 * the app flips the same value.
 */
abstract class SafeToSpendWidget : HomeWidgetProvider() {

    protected abstract val layout: Int

    override fun onUpdate(
        context: Context,
        appWidgetManager: AppWidgetManager,
        appWidgetIds: IntArray,
        widgetData: SharedPreferences,
    ) {
        for (id in appWidgetIds) {
            appWidgetManager.updateAppWidget(id, render(context, widgetData))
        }
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == ACTION_TOGGLE_AMOUNTS) {
            val prefs = HomeWidgetPlugin.getData(context)
            val hidden = prefs.getBoolean(HIDE_AMOUNTS, false)
            prefs.edit().putBoolean(HIDE_AMOUNTS, !hidden).apply()
            redrawAll(context)
            return
        }
        super.onReceive(context, intent)
    }

    private fun render(context: Context, prefs: SharedPreferences): RemoteViews {
        val views = RemoteViews(context.packageName, layout)
        views.setOnClickPendingIntent(android.R.id.background, launch(context, "open"))
        views.setOnClickPendingIntent(R.id.widget_scan, launch(context, "scan"))

        val summary = prefs.getString(SUMMARY, null)?.let {
            try {
                JSONObject(it)
            } catch (_: Exception) {
                null
            }
        }
        if (summary == null) {
            showMessage(
                views,
                prefs.getString(SIGNED_OUT, null)
                    ?: context.getString(R.string.widget_signed_out),
                signedIn = false,
            )
            return views
        }

        // Scandy's months are the phone's calendar months, as in the app.
        // Locale.ROOT, or a phone set to Arabic writes these digits as
        // ٢٠٢٦, which never matches the app's "2026-10".
        val now = Calendar.getInstance()
        val month = String.format(
            Locale.ROOT, "%04d-%02d", now.get(Calendar.YEAR), now.get(Calendar.MONTH) + 1,
        )
        // Every visibility is set in every state, not only the ones that
        // differ from the XML: a launcher redrawing the same layout reapplies
        // these to the views it already has, so whatever the last state hid
        // stays hidden unless it is shown again here.
        views.setTextViewText(R.id.widget_updated, summary.optString("updated"))
        views.setViewVisibility(R.id.widget_updated, View.VISIBLE)
        views.setViewVisibility(R.id.widget_scan, View.VISIBLE)
        if (summary.optString("month") != month) {
            showMessage(views, summary.optString("label_stale"), signedIn = true)
            return views
        }

        val hidden = prefs.getBoolean(HIDE_AMOUNTS, false)
        val day = now.get(Calendar.DAY_OF_MONTH)
        fun amount(key: String) = if (hidden) MASK else summary.optString(key)

        for (id in FIGURE_VIEWS) views.setViewVisibility(id, View.VISIBLE)
        views.setViewVisibility(R.id.widget_message, View.GONE)

        views.setTextViewText(R.id.widget_eyebrow, summary.optString("eyebrow"))
        views.setImageViewResource(
            R.id.widget_eye,
            if (hidden) R.drawable.ic_widget_hidden else R.drawable.ic_widget_visible,
        )
        views.setContentDescription(
            R.id.widget_eye,
            summary.optString(if (hidden) "label_show" else "label_hide"),
        )
        views.setOnClickPendingIntent(R.id.widget_eye, toggle(context))

        views.setTextViewText(
            R.id.widget_safe,
            if (hidden) "RM $MASK" else summary.optString("safe"),
        )
        views.setTextColor(
            R.id.widget_safe,
            context.getColor(
                if (summary.optBoolean("overspent")) R.color.widget_negative
                else R.color.widget_accent,
            ),
        )
        views.setTextViewText(
            R.id.widget_per_day,
            summary.optString(if (hidden) "days_left_$day" else "per_day_$day"),
        )

        // The rest of the app's card, which only the medium layout has room for.
        if (layout == R.layout.widget_safe_to_spend_medium) {
            // The bar is a picture of the same figures, so it goes with them.
            views.setViewVisibility(
                R.id.widget_bar,
                if (hidden) View.INVISIBLE else View.VISIBLE,
            )
            views.setProgressBar(
                R.id.widget_bar_committed, 1000, summary.optInt("committed_permille"), false,
            )
            views.setProgressBar(
                R.id.widget_bar_spent, 1000, summary.optInt("spent_permille"), false,
            )
            views.setTextViewText(R.id.widget_label_in, summary.optString("label_in"))
            views.setTextViewText(R.id.widget_label_spent, summary.optString("label_spent"))
            views.setTextViewText(R.id.widget_label_due, summary.optString("label_due"))
            views.setTextViewText(R.id.widget_in, amount("in"))
            views.setTextViewText(R.id.widget_spent, amount("spent"))
            views.setTextViewText(R.id.widget_due, amount("due"))
            views.setTextViewText(R.id.widget_label_balance, summary.optString("label_balance"))
            views.setTextViewText(R.id.widget_balance, amount("balance"))
            views.setTextViewText(R.id.widget_scan_label, summary.optString("label_scan"))
        }
        return views
    }

    /**
     * A sentence in place of the figures. Signed in, the scan button and the
     * time of the last update stay: both still mean something.
     */
    private fun showMessage(views: RemoteViews, message: String, signedIn: Boolean) {
        for (id in FIGURE_VIEWS) views.setViewVisibility(id, View.GONE)
        views.setViewVisibility(R.id.widget_message, View.VISIBLE)
        views.setTextViewText(R.id.widget_message, message)
        if (!signedIn) {
            views.setViewVisibility(R.id.widget_updated, View.GONE)
            views.setViewVisibility(R.id.widget_scan, View.GONE)
        }
    }

    /** Opens Scandy; AppShell reads the host, and "scan" goes to the scanner. */
    private fun launch(context: Context, host: String): PendingIntent =
        HomeWidgetLaunchIntent.getActivity(
            context,
            MainActivity::class.java,
            Uri.parse("scandy-widget://$host"),
        )

    private fun toggle(context: Context): PendingIntent =
        PendingIntent.getBroadcast(
            context,
            0,
            Intent(context, javaClass).setAction(ACTION_TOGGLE_AMOUNTS),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )

    companion object {
        private const val ACTION_TOGGLE_AMOUNTS = "com.jinwei.scandy.widget.TOGGLE_AMOUNTS"

        // Keys written by HomeWidgetSync.
        private const val SUMMARY = "summary"
        private const val SIGNED_OUT = "label_signed_out"
        private const val HIDE_AMOUNTS = "hide_amounts"

        private const val MASK = "••••"

        /**
         * What a message replaces. Not the header itself: on the medium
         * widget it also carries "Updated …", which still matters once the
         * month is over. With all of its other children gone it takes no room.
         */
        private val FIGURE_VIEWS = intArrayOf(
            R.id.widget_eyebrow, R.id.widget_eye, R.id.widget_safe, R.id.widget_figures,
        )

        /** Both sizes, so hiding amounts on one hides them on every widget. */
        private val providers = listOf(
            SafeToSpendSmallWidget::class.java,
            SafeToSpendMediumWidget::class.java,
        )

        fun redrawAll(context: Context) {
            val manager = AppWidgetManager.getInstance(context)
            for (provider in providers) {
                val ids = manager.getAppWidgetIds(ComponentName(context, provider))
                if (ids.isEmpty()) continue
                context.sendBroadcast(
                    Intent(context, provider)
                        .setAction(AppWidgetManager.ACTION_APPWIDGET_UPDATE)
                        .putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids),
                )
            }
        }
    }
}

class SafeToSpendSmallWidget : SafeToSpendWidget() {
    override val layout = R.layout.widget_safe_to_spend_small
}

class SafeToSpendMediumWidget : SafeToSpendWidget() {
    override val layout = R.layout.widget_safe_to_spend_medium
}
