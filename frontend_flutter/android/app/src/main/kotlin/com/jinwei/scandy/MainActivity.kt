package com.jinwei.scandy

import android.content.Intent
import io.flutter.embedding.android.FlutterActivity

class MainActivity : FlutterActivity() {
    /**
     * Keeps getIntent() pointing at the intent that actually opened the app.
     *
     * Scandy's task survives its process. Tapping Scan on the home-screen
     * widget after Android has killed the app therefore recreates this
     * activity from the task's original launcher intent and hands the
     * widget's intent over separately, here -- a few hundred milliseconds
     * before Dart is listening for it. home_widget's "launched from the
     * widget?" check reads getIntent(), so without this it saw the launcher
     * intent and the app opened on Home instead of the scanner.
     */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
    }
}
