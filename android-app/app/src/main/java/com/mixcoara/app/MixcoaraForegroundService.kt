package com.mixcoara.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import java.util.concurrent.Executors

class MixcoaraForegroundService : Service() {
    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null
    private val bridge by lazy { PythonBridge(this) }
    private val inboxActions = Executors.newSingleThreadExecutor()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        createChannels()
        acquireLocks()
    }

    override fun onDestroy() {
        releaseLocks()
        inboxActions.shutdown()
        super.onDestroy()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action
        if (action == ACTION_START_INBOX) {
            val mode = intent?.getStringExtra(EXTRA_MODE).orEmpty()
            val sessionId = intent?.getStringExtra(EXTRA_SESSION_ID).orEmpty()
            if (mode !in setOf("local", "cloud") || sessionId.isBlank()) {
                stopSelf(startId)
                return START_NOT_STICKY
            }
            val key = "$mode:$sessionId"
            activeInboxSessions[key] = mode to sessionId
            showInboxNotification()
            inboxActions.execute {
                val result = runCatching { bridge.startInboxMonitor(mode, sessionId) }.getOrNull()
                if (result == null || !result.ok) {
                    activeInboxSessions.remove(key)
                    activeInboxPaths.remove(key)
                    notifyFinished(
                        this,
                        "No se pudo iniciar la carpeta de entrada",
                        result?.message ?: "No se pudo iniciar la vigilancia en segundo plano.",
                        true,
                    )
                    stopIfIdle(startId)
                } else {
                    val path = result.data?.optString("path").orEmpty()
                    activeInboxPaths[key] = path
                    showInboxNotification(path)
                }
            }
            return START_NOT_STICKY
        }
        if (action == ACTION_STOP_INBOX) {
            val mode = intent?.getStringExtra(EXTRA_MODE).orEmpty()
            val sessionId = intent?.getStringExtra(EXTRA_SESSION_ID).orEmpty()
            inboxActions.execute {
                val result = runCatching { bridge.stopInboxMonitor(mode, sessionId) }.getOrNull()
                if (result == null || !result.ok) {
                    notifyFinished(
                        this,
                        "La importación sigue en curso",
                        result?.message ?: "No se pudo detener la carpeta de entrada.",
                        true,
                    )
                } else {
                    activeInboxSessions.remove("$mode:$sessionId")
                    activeInboxPaths.remove("$mode:$sessionId")
                    stopIfIdle(startId)
                }
            }
            return START_NOT_STICKY
        }
        if (action == ACTION_STOP) {
            releaseLocks()
            stopIfIdle(startId)
            return START_NOT_STICKY
        }

        acquireLocks()

        val title = intent?.getStringExtra(EXTRA_TITLE) ?: "Mixcoara"
        val text = intent?.getStringExtra(EXTRA_TEXT) ?: "Transferencia segura en curso…"
        val progress = intent?.getIntExtra(EXTRA_PROGRESS, -1) ?: -1
        val max = intent?.getIntExtra(EXTRA_MAX, 100) ?: 100

        val notification = buildNotification(title, text, progress, max)
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC,
                )
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
        }
        return START_REDELIVER_INTENT
    }

    private fun showInboxNotification(path: String = "") {
        releaseLocks()
        val notification = buildNotification(
            "Mixcoara · Entrada vigilada",
            if (path.isBlank()) {
                "Esperando 5 minutos sin cambios para cifrar los archivos en la raíz."
            } else {
                "Archivos en claro durante la espera. Evita sincronizar esta carpeta: $path"
            },
            -1,
            100,
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
            )
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun stopIfIdle(startId: Int) {
        if (activeInboxSessions.isNotEmpty()) {
            showInboxNotification(activeInboxPaths.values.firstOrNull().orEmpty())
            return
        }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf(startId)
    }

    private fun acquireLocks() {
        runCatching {
            if (wakeLock == null) {
                val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
                wakeLock =
                    pm.newWakeLock(
                        PowerManager.PARTIAL_WAKE_LOCK,
                        "Mixcoara::TransferWakeLock",
                    ).apply {
                        setReferenceCounted(false)
                    }
            }
            if (wakeLock?.isHeld == false) {
                wakeLock?.acquire(6 * 60 * 60 * 1000L) // Hasta 6 horas por operación
            }
        }
        runCatching {
            if (wifiLock == null) {
                val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
                val lockMode =
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                        WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                    } else {
                        @Suppress("DEPRECATION")
                        WifiManager.WIFI_MODE_FULL_HIGH_PERF
                    }
                wifiLock =
                    wm.createWifiLock(lockMode, "Mixcoara::TransferWifiLock").apply {
                        setReferenceCounted(false)
                    }
            }
            if (wifiLock?.isHeld == false) {
                wifiLock?.acquire()
            }
        }
    }

    private fun releaseLocks() {
        runCatching {
            if (wakeLock?.isHeld == true) {
                wakeLock?.release()
            }
        }
        runCatching {
            if (wifiLock?.isHeld == true) {
                wifiLock?.release()
            }
        }
    }

    private fun createChannels() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val progressChannel =
                NotificationChannel(
                    CHANNEL_ID,
                    "Transferencias de Mixcoara en curso",
                    NotificationManager.IMPORTANCE_LOW,
                ).apply {
                    description = "Muestra el avance en vivo de subidas y descargas cifradas."
                    setShowBadge(false)
                }
            val resultChannel =
                NotificationChannel(
                    RESULT_CHANNEL_ID,
                    "Resultados de transferencias de Mixcoara",
                    NotificationManager.IMPORTANCE_DEFAULT,
                ).apply {
                    description = "Avisa cuando concluye o falla una subida o descarga."
                }
            manager.createNotificationChannel(progressChannel)
            manager.createNotificationChannel(resultChannel)
        }
    }

    private fun buildNotification(
        title: String,
        text: String,
        progress: Int,
        max: Int,
    ): Notification {
        val openAppIntent =
            Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
            }
        val pendingIntent =
            PendingIntent.getActivity(
                this,
                0,
                openAppIntent,
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )

        val builder =
            NotificationCompat.Builder(this, CHANNEL_ID)
                .setContentTitle(title)
                .setContentText(text)
                .setStyle(NotificationCompat.BigTextStyle().bigText(text))
                .setSmallIcon(android.R.drawable.stat_sys_upload)
                .setContentIntent(pendingIntent)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setCategory(NotificationCompat.CATEGORY_PROGRESS)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)

        if (progress >= 0) {
            builder.setProgress(max, progress, false)
        } else {
            builder.setProgress(0, 0, true)
        }

        return builder.build()
    }

    companion object {
        private const val CHANNEL_ID = "mixcoara_transfers"
        private const val RESULT_CHANNEL_ID = "mixcoara_transfer_results"
        private const val NOTIFICATION_ID = 7001
        private const val RESULT_NOTIFICATION_ID = 7002
        private const val ACTION_UPDATE = "com.mixcoara.app.ACTION_UPDATE"
        private const val ACTION_STOP = "com.mixcoara.app.ACTION_STOP"
        private const val ACTION_START_INBOX = "com.mixcoara.app.ACTION_START_INBOX"
        private const val ACTION_STOP_INBOX = "com.mixcoara.app.ACTION_STOP_INBOX"
        private const val EXTRA_TITLE = "extra_title"
        private const val EXTRA_TEXT = "extra_text"
        private const val EXTRA_PROGRESS = "extra_progress"
        private const val EXTRA_MAX = "extra_max"
        private const val EXTRA_MODE = "extra_mode"
        private const val EXTRA_SESSION_ID = "extra_session_id"
        private val activeInboxSessions = java.util.concurrent.ConcurrentHashMap<String, Pair<String, String>>()
        private val activeInboxPaths = java.util.concurrent.ConcurrentHashMap<String, String>()

        fun isMonitoring(mode: String, sessionId: String): Boolean =
            activeInboxSessions.containsKey("$mode:$sessionId")

        fun startInboxMonitoring(context: Context, mode: String, sessionId: String): Boolean {
            val key = "$mode:$sessionId"
            activeInboxSessions[key] = mode to sessionId
            val started = runCatching {
                val intent =
                    Intent(context, MixcoaraForegroundService::class.java).apply {
                        action = ACTION_START_INBOX
                        putExtra(EXTRA_MODE, mode)
                        putExtra(EXTRA_SESSION_ID, sessionId)
                    }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
                true
            }.getOrDefault(false)
            if (!started) {
                activeInboxSessions.remove(key)
                activeInboxPaths.remove(key)
            }
            return started
        }

        fun stopInboxMonitoring(context: Context, mode: String, sessionId: String): Boolean =
            runCatching {
                val intent =
                    Intent(context, MixcoaraForegroundService::class.java).apply {
                        action = ACTION_STOP_INBOX
                        putExtra(EXTRA_MODE, mode)
                        putExtra(EXTRA_SESSION_ID, sessionId)
                    }
                context.startService(intent)
                true
            }.getOrDefault(false)

        fun update(context: Context, title: String, text: String, progress: Int = -1, max: Int = 100) {
            runCatching {
                val intent =
                    Intent(context, MixcoaraForegroundService::class.java).apply {
                        action = ACTION_UPDATE
                        putExtra(EXTRA_TITLE, title)
                        putExtra(EXTRA_TEXT, text)
                        putExtra(EXTRA_PROGRESS, progress)
                        putExtra(EXTRA_MAX, max)
                    }
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    context.startForegroundService(intent)
                } else {
                    context.startService(intent)
                }
            }
        }

        fun stop(context: Context) {
            runCatching {
                val intent =
                    Intent(context, MixcoaraForegroundService::class.java).apply {
                        action = ACTION_STOP
                    }
                context.startService(intent)
            }
        }

        fun notifyFinished(context: Context, title: String, message: String, isError: Boolean = false) {
            runCatching {
                val manager = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    val resultChannel =
                        NotificationChannel(
                            RESULT_CHANNEL_ID,
                            "Resultados de transferencias de Mixcoara",
                            NotificationManager.IMPORTANCE_DEFAULT,
                        )
                    manager.createNotificationChannel(resultChannel)
                }
                val openAppIntent =
                    Intent(context, MainActivity::class.java).apply {
                        flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
                    }
                val pendingIntent =
                    PendingIntent.getActivity(
                        context,
                        1,
                        openAppIntent,
                        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                    )
                val notification =
                    NotificationCompat.Builder(context, RESULT_CHANNEL_ID)
                        .setSmallIcon(
                            if (isError) android.R.drawable.stat_notify_error
                            else android.R.drawable.stat_sys_upload_done,
                        )
                        .setContentTitle(title)
                        .setContentText(message)
                        .setStyle(NotificationCompat.BigTextStyle().bigText(message))
                        .setContentIntent(pendingIntent)
                        .setAutoCancel(true)
                        .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                        .build()
                manager.notify(RESULT_NOTIFICATION_ID, notification)
            }
        }
    }
}
