package com.mucstream.provision

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray
import org.json.JSONObject
import java.net.Inet6Address
import java.net.InetAddress
import java.net.Socket
import java.net.URL
import java.security.MessageDigest
import java.security.Principal
import java.security.PrivateKey
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.concurrent.Executors
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLEngine
import javax.net.ssl.X509ExtendedKeyManager
import javax.net.ssl.X509TrustManager

/** A streamer seen on the local network. */
data class Online(
    val name: String,
    val host: InetAddress,
    val port: Int,
    /** null until checked; false if this phone has no valid certificate for it. */
    val paired: Boolean? = null,
    val status: JSONObject? = null,
) {
    val ssid: String get() = status?.optString("ssid").orEmpty()

    /** True when the streamer has an address on a wired interface (eth0, or end0 and the like). */
    val wired: Boolean get() = status?.optJSONObject("addresses")?.keys()?.asSequence()
        ?.any { it.startsWith("eth") || it.startsWith("en") } == true

    /** What the streamer is connected through: its Wi-Fi network's name, else "Wired", else "". */
    val network: String get() = ssid.ifEmpty { if (wired) "Wired" else "" }
}

/** One second of one interface: bytes in/out, drops+errors, two unused ping slots (null, 0), link up, Wi-Fi dBm. */
data class NetPoint(
    val rx: Long, val tx: Long, val drops: Int, val rtt: Double?, val lost: Int, val up: Boolean, val signal: Int?,
    /** [Remote.MPD] only: playback kept time this second. (Its rx is the stream's bytes/s, up = playing.) */
    val smooth: Boolean = true,
    /** Negotiated link rate in Mb/s (Wi-Fi bitrate or Ethernet speed), if known. */
    val link: Int? = null,
)

data class Phone(val id: String, val name: String, val you: Boolean, val browser: Boolean = false)

/** A browser waiting to sign in to the streamer's web settings: the person types [pin] there. */
data class SignIn(val pin: String, val browser: String, val address: String, val expires: Long) {
    companion object {
        /** From GET /status's "signin" (absent on older streamers). */
        fun parse(status: JSONObject?): List<SignIn> {
            val arr = status?.optJSONArray("signin") ?: return emptyList()
            return (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                val pin = o.optString("pin")
                if (pin.length != 6) null
                else SignIn(pin, o.optString("name").ifEmpty { "Browser" }, o.optString("address"), o.optLong("expires"))
            }
        }
    }
}

/** A factory reset asked for in the streamer's web settings: the person types [pin] there. */
data class ResetAsk(val pin: String, val browser: String, val address: String) {
    companion object {
        /** From GET /status's "reset" (absent on older streamers). */
        fun parse(status: JSONObject?): ResetAsk? {
            val o = status?.optJSONArray("reset")?.optJSONObject(0) ?: return null
            val pin = o.optString("pin")
            return if (pin.length == 6) ResetAsk(pin, o.optString("name").ifEmpty { "Browser" }, o.optString("address")) else null
        }
    }
}

/** A streamer's optional volume control (GET /volume). [level] is 0-100, or null while it is off or mpd isn't answering. */
data class VolumeState(val enabled: Boolean, val level: Int?) {
    companion object {
        fun parse(body: String): VolumeState? = runCatching {
            val j = JSONObject(body)
            val on = j.getBoolean("enabled")
            VolumeState(on, if (on && !j.isNull("level")) j.optInt("level", -1).takeIf { it in 0..100 } else null)
        }.getOrNull()
    }
}

/** A media server the streamer was given by address (GET /libraries, "added"). */
data class AddedLibrary(val name: String, val location: String, val offline: Boolean)

/**
 * Finds streamers on the local network (mDNS `_mucstream._tcp`) and talks to
 * them over HTTPS with mutual TLS. Each streamer is its own CA: it certified
 * this phone's keystore key at pairing, and the phone accepts only a server
 * certificate signed by that streamer's CA.
 */
class Remote(context: Context, private val store: StreamerStore) {
    private val nsd = context.getSystemService(NsdManager::class.java)
    /** Keeps Wi-Fi delivering mDNS multicast while the app is open. */
    private val multicast = context.applicationContext.getSystemService(android.net.wifi.WifiManager::class.java)
        ?.createMulticastLock("mucstream-mdns")?.apply { setReferenceCounted(false) }
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newFixedThreadPool(2)

    /** Online streamers by hostname. */
    val online = mutableStateMapOf<String, Online>()
    /** Phones paired with the selected streamer. */
    val phones = mutableStateListOf<Phone>()
    /** Networks the selected streamer can see. */
    val networks = mutableStateListOf<String>()
    /** Short status line for the control screen ("" when nothing to say), and the streamer it is about. */
    private var message by mutableStateOf("")
    private var messageName by mutableStateOf<String?>(null)

    /** The status line for [name]'s control screen: a message about another streamer isn't shown there. */
    fun messageFor(name: String) = if (messageName == name) message else ""

    private fun say(name: String, text: String) { messageName = name; message = text }

    /** Clears an old message for [name] (one left by an earlier request). */
    fun clearMessage(name: String) { if (messageName == name) message = "" }
    var busy by mutableStateOf(false); private set
    /** Last 5 minutes of 1 s network samples for the open streamer, by interface (plus [MPD]). */
    val net = mutableStateMapOf<String, List<NetPoint>>()
    private var netSeq = 0L
    private var netName: String? = null

    /** Hostname of the streamer whose controls are open, or null. */
    var selected by mutableStateOf<String?>(null)

    /** Hostname of the streamer whose player is open, or null. */
    var player by mutableStateOf<String?>(null)

    /** Opens the player for a paired streamer, its controls (and pairing) otherwise. */
    fun open(name: String) {
        val paired = online[name]?.paired
        if (paired == true || (paired == null && store.credentials(name) != null)) player = name else selected = name
    }

    private var discovering = false
    private val infoCallbacks = mutableMapOf<String, NsdManager.ServiceInfoCallback>()

    private val discovery = object : NsdManager.DiscoveryListener {
        override fun onDiscoveryStarted(type: String) {}
        override fun onDiscoveryStopped(type: String) {}
        override fun onStartDiscoveryFailed(type: String, code: Int) { discovering = false }
        override fun onStopDiscoveryFailed(type: String, code: Int) {}
        override fun onServiceFound(info: NsdServiceInfo) = watch(info)
        override fun onServiceLost(info: NsdServiceInfo) = goneLater(nameOf[info.serviceName] ?: info.serviceName)
    }

    /** True while the app is on screen (between onStart and onStop). */
    var foreground by mutableStateOf(false); private set

    fun start() {
        foreground = true
        if (discovering) return
        discovering = true
        runCatching { multicast?.acquire() }
        runCatching { nsd.discoverServices(TYPE, NsdManager.PROTOCOL_DNS_SD, discovery) }
            .onFailure { discovering = false }
    }

    fun stop() {
        foreground = false
        if (!discovering) return
        discovering = false
        runCatching { multicast?.release() }
        runCatching { nsd.stopServiceDiscovery(discovery) }
        infoCallbacks.values.forEach { runCatching { nsd.unregisterServiceInfoCallback(it) } }
        infoCallbacks.clear()
        nameOf.clear()
    }

    private val pendingGone = mutableMapOf<String, Runnable>()

    /**
     * mDNS on Android drops and re-finds services now and then; only call a
     * streamer offline when it stays gone, so the indicator doesn't flicker.
     */
    private fun goneLater(name: String) {
        main.post { if (name !in pendingGone) scheduleProbe(name, GONE_DELAY_MS) }
    }

    /**
     * mDNS said the streamer left, but phones often miss announcements
     * (multicast is unreliable on Wi-Fi, especially in power save). Ask the
     * streamer directly: if it still answers, keep it online and ask again
     * later; only call it offline when it really doesn't answer.
     */
    private fun scheduleProbe(name: String, delay: Long) {
        val r = Runnable {
            val o = online[name]
            if (o == null) { pendingGone.remove(name); return@Runnable }
            io.execute {
                val (rc, _) = call(o, "GET", "/status")
                main.post {
                    if (name !in pendingGone) return@post   // found again meanwhile
                    // -2: something else answers at that address now (another streamer took it, or this one was
                    // factory reset and came back as mucstreamer): the one we knew is gone.
                    if (rc == -1 || rc == -2) {
                        pendingGone.remove(name); online.remove(name)
                        if (name in powerAction) sawDown += name
                    } else scheduleProbe(name, PROBE_MS)
                }
            }
        }
        pendingGone[name] = r
        main.postDelayed(r, delay)
    }

    /** mDNS service name -> the name the streamer is known by here (they differ only after an avahi rename). */
    private val nameOf = mutableMapOf<String, String>()

    /**
     * avahi sometimes renames a streamer to "<host>-2" after a false name conflict (it can clash with its own
     * records while an address changes). The streamer is still the one we paired with, so a "-N" name with no
     * pairing of its own is matched to the paired "<host>", as long as "<host>" itself isn't also announced.
     * Safe: calls to it still only trust the CA pinned for "<host>", so another device can't pass as it.
     */
    private fun localName(service: String): String {
        if (store.credentials(service) != null) return service
        val base = RENAMED.matchEntire(service)?.groupValues?.get(1) ?: return service
        return if (store.credentials(base) != null && base !in infoCallbacks) base else service
    }

    private fun watch(info: NsdServiceInfo) {
        val service = info.serviceName
        if (service in infoCallbacks) return
        val name = localName(service)
        nameOf[service] = name
        val cb = object : NsdManager.ServiceInfoCallback {
            override fun onServiceInfoCallbackRegistrationFailed(code: Int) {}
            override fun onServiceUpdated(si: NsdServiceInfo) {
                // Prefer IPv4: simpler and always routable on a home network.
                val host = si.hostAddresses.firstOrNull { it !is Inet6Address }
                    ?: si.hostAddresses.firstOrNull() ?: return
                main.post {
                    pendingGone.remove(name)?.let { main.removeCallbacks(it) }
                    if (name in sawDown && name !in online) { powerAction.remove(name); sawDown.remove(name) }
                    val old = online[name]
                    online[name] = Online(name, host, si.port, old?.paired, old?.status)
                    if (store.credentials(name) == null && store.pairPending(name)) pair(name, "")
                    else refresh(name)
                }
            }
            override fun onServiceLost() = goneLater(name)
            override fun onServiceInfoCallbackUnregistered() {}
        }
        infoCallbacks[service] = cb
        runCatching { nsd.registerServiceInfoCallback(info, { it.run() }, cb) }
    }

    // ---------------------------------------------------------- commands

    /** Status, which also tells whether this phone is (still) paired. */
    fun refresh(name: String) {
        val o = online[name] ?: return
        if (store.credentials(name) == null) {
            online[name] = o.copy(paired = false)
            return
        }
        io.execute {
            val (code, body) = call(o, "GET", "/status")
            main.post {
                if (name in powerAction) {
                    if (code != 200) sawDown += name
                    else if (name in sawDown) { powerAction.remove(name); sawDown.remove(name) }
                }
                val cur = online[name] ?: return@post
                // Paired over Wi-Fi before this fix: list it under My streamers now.
                if (code == 200) store.rememberPaired(name)
                val status = if (code == 200) runCatching { JSONObject(body) }.getOrNull() else null
                status?.let { store.rememberOutput(name, it.optString("output")) }
                online[name] = when (code) {
                    200 -> cur.copy(paired = true, status = status)
                    401, -2 -> cur.copy(paired = false)
                    else -> cur
                }
            }
        }
    }

    /** mpd's format while playing, e.g. "44100:16:2"; "" otherwise. */
    var audio by mutableStateOf(""); private set

    /** What is playing when it isn't mpd (its process name), or "". */
    var other by mutableStateOf(""); private set

    fun resetNet() { net.clear(); netSeq = 0; netName = null; audio = ""; other = "" }

    /** Asks the streamer to start sampling the network for this phone. */
    suspend fun startNet(name: String) {
        val o = online[name] ?: return
        kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { call(o, "POST", "/net/start", "{}") }
    }

    /** Tells the streamer this phone stopped watching (it also times out on its own). */
    fun stopNet(name: String) {
        val o = online[name] ?: return
        io.execute { call(o, "POST", "/net/stop", "{}") }
    }

    /** Fetches network samples newer than the last ones seen. Call from the main thread. */
    suspend fun pollNet(name: String) {
        val o = online[name] ?: return
        if (netName != name) { net.clear(); netSeq = 0; netName = name }
        val (code, body) = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            call(o, "GET", "/net?after=$netSeq")
        }
        if (code != 200 || netName != name) return
        val j = runCatching { JSONObject(body) }.getOrNull() ?: return
        audio = j.optString("audio")
        other = j.optString("other")
        val seq = j.optLong("seq")
        val samples = j.optJSONArray("samples") ?: return
        if (seq < netSeq) net.clear()  // streamer restarted
        netSeq = seq
        val add = mutableMapOf<String, MutableList<NetPoint>>()
        val names = (net.keys + (0 until samples.length()).flatMap { samples.getJSONObject(it).keys().asSequence().toList() }).toSet()
        for (i in 0 until samples.length()) {
            val s = samples.getJSONObject(i)
            for (k in names) {
                val a = s.optJSONArray(k)
                add.getOrPut(k) { mutableListOf() } += if (a == null) NetPoint(0, 0, 0, null, 0, false, null)
                else if (k == MPD) NetPoint(a.optLong(1) * 125, 0, 0, null, 0, a.optInt(0) == 1, null, a.optInt(2) != 0)
                else NetPoint(
                    a.optLong(0), a.optLong(1), a.optInt(2),
                    if (a.isNull(3)) null else a.optDouble(3), a.optInt(4), a.optInt(5) == 1,
                    if (a.isNull(6)) null else a.optInt(6),
                    link = if (a.length() > 7 && !a.isNull(7)) a.optInt(7) else null,
                )
            }
        }
        for ((k, pts) in add) net[k] = ((net[k] ?: emptyList()) + pts).takeLast(NET_WINDOW)
    }

    /** Asks the streamer to certify this phone. [code] may be empty. */
    fun pair(name: String, code: String) {
        val o = online[name] ?: return
        say(name, ""); busy = true
        io.execute {
            val payload = JSONObject()
                .put("pubkey", store.phonePublicKey())
                .put("name", Build.MODEL)
            if (code.isNotBlank()) payload.put("code", code.filter(Char::isDigit))
            val (rc, body) = call(o, "POST", "/pair", payload.toString(), pairing = true)
            var ok = false
            // 403 says whether the streamer already has a phone (then only a code from it will do).
            val hasPhone = rc == 403 && runCatching { JSONObject(body).optBoolean("paired") }.getOrDefault(false)
            if (rc == 200) runCatching {
                val j = JSONObject(body)
                val cert = Base64.decode(j.getString("cert"), Base64.NO_WRAP)
                val ca = Base64.decode(j.getString("ca"), Base64.NO_WRAP)
                // The CA must match what the streamer told us over Bluetooth, if it did.
                val pinned = store.pinnedCa(name)
                if (pinned == null || pinned.equals(sha256(ca), ignoreCase = true)) {
                    store.saveCredentials(name, cert, ca); ok = true
                }
            }
            main.post {
                busy = false
                say(name, when {
                    ok -> ""
                    rc == 403 && code.isNotBlank() -> "Wrong or expired code"
                    rc == 403 && hasPhone -> "$name is paired with another phone. On it, tap ADD under PHONES, then enter the code here"
                    rc == 403 -> "Unplug $name, plug it back in, then tap Pair within 3 minutes"
                    rc == 200 -> "This isn't the streamer you set up"
                    else -> "Couldn't reach $name"
                })
                if (ok) { store.rememberPaired(name); refresh(name) }
            }
        }
    }

    fun loadPhones(name: String) = get(name, "/phones") { body ->
        val arr = JSONArray(body)
        phones.clear()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            phones += Phone(o.getString("id"), o.optString("name"), o.optBoolean("you"), o.optString("kind") == "browser")
        }
    }

    fun removePhone(name: String, phone: Phone) = post(name, "/phones/remove", JSONObject().put("id", phone.id)) {
        if (phone.you) store.forgetCredentials(name)
        loadPhones(name); refresh(name)
    }

    /**
     * Tells the streamer to drop this phone's certificate, then [done] runs
     * whether or not it was reachable. An unreachable streamer expires the
     * phone on its own after 60 days unused.
     */
    fun unpair(name: String, done: () -> Unit) {
        val o = online[name]
        if (o == null || store.credentials(name) == null) return done()
        io.execute {
            runCatching { call(o, "POST", "/unpair", "{}") }
            main.post { online[name] = o.copy(paired = false); done() }
        }
    }

    /** One-time code for pairing another phone (shown until dismissed), or null. */
    var pairCode by mutableStateOf<String?>(null)

    /** Asks the streamer for a one-time code another phone can pair with (valid 5 minutes). */
    fun makePairCode(name: String) {
        val o = online[name] ?: return
        say(name, ""); busy = true
        io.execute {
            val (rc, body) = call(o, "POST", "/pair/code", "{}")
            val c = if (rc == 200) runCatching { JSONObject(body).getString("code") }.getOrNull() else null
            main.post {
                busy = false
                if (c != null) pairCode = c else failed(name, rc)
            }
        }
    }

    /** Until when (ms) each streamer blinks for Identify, as far as this phone knows. */
    val identifying = mutableStateMapOf<String, Long>()

    /** Identify: [name] blinks its green light (and shows its name on an HDMI screen) for 30 s; [on] false stops it. */
    fun identify(name: String, on: Boolean) =
        post(name, "/identify", JSONObject().put("seconds", if (on) IDENTIFY_SECONDS else 0)) {
            if (on) identifying[name] = System.currentTimeMillis() + IDENTIFY_SECONDS * 1000L else identifying.remove(name)
        }

    /** Renames [old] to [new]; this phone's pairing and rows follow the name. */
    fun rename(old: String, new: String) = post(old, "/name", JSONObject().put("name", new)) {
        store.rename(old, new)
        online.remove(old)?.let { online[new] = it.copy(name = new) }
        nameOf.entries.filter { it.value == old }.forEach { it.setValue(new) }
        if (selected == old) selected = new
        if (player == old) player = null
        refresh(new)
    }

    /** Media servers added to the selected streamer by address. */
    val libraries = mutableStateListOf<AddedLibrary>()

    fun loadLibraries(name: String) = get(name, "/libraries") { body ->
        val arr = JSONObject(body).optJSONArray("libraries") ?: JSONArray()
        libraries.clear()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            if (o.optBoolean("added")) libraries += AddedLibrary(
                o.optString("name").ifEmpty { hostOf(o.optString("location")) }, o.optString("location"), o.optBoolean("offline"))
        }
    }

    /** Adds a media server by host name, address or URL; the streamer says why if it finds none. */
    fun addLibrary(name: String, host: String) {
        val o = online[name] ?: return
        say(name, ""); busy = true
        io.execute {
            val (rc, body) = call(o, "POST", "/libraries/add", JSONObject().put("host", host.trim()).toString())
            main.post {
                busy = false
                when (rc) {
                    200 -> loadLibraries(name)
                    400 -> say(name, runCatching { JSONObject(body).optString("error") }.getOrNull().orEmpty()
                        .replaceFirstChar { it.uppercase() }.ifEmpty { "No library found there" })
                    else -> failed(name, rc)
                }
            }
        }
    }

    fun removeLibrary(name: String, location: String) =
        post(name, "/libraries/remove", JSONObject().put("location", location)) { loadLibraries(name) }

    /** The streamer being factory reset from this phone (its screen shows until it has gone), or null. */
    var resetting by mutableStateOf<String?>(null)

    /**
     * Factory reset: [typed] must be [name]. Once the streamer has started it, this phone forgets
     * everything about it: its row, pairing, pinned CA, and the lists it saved from the streamer's own
     * media server (Qobuz). The streamer comes back as "mucstreamer", waiting for Bluetooth setup.
     */
    fun factoryReset(name: String, typed: String) {
        val o = online[name] ?: return
        say(name, ""); busy = true
        io.execute {
            // Its own media servers, to drop the lists saved from them.
            val own = runCatching {
                val (rc, body) = call(o, "GET", "/music")
                val libs = if (rc == 200) JSONObject(body).optJSONArray("libraries") else null
                (0 until (libs?.length() ?: 0)).mapNotNull { i ->
                    libs!!.getJSONObject(i).takeIf { it.optBoolean("local") }?.optString("udn")?.ifEmpty { null }
                }
            }.getOrDefault(emptyList())
            val (rc, body) = call(o, "POST", "/factory-reset", JSONObject().put("name", typed.trim()).toString())
            if (rc == 202) own.forEach { ListStore.forget("$it|") }
            main.post {
                busy = false
                if (rc == 202) {
                    store.forgetAll(name)
                    online.remove(name)
                    identifying.remove(name)
                    if (player == name) player = null
                    selected = null
                    resetting = name
                    main.postDelayed({ if (resetting == name) resetting = null }, RESET_SCREEN_MS)
                } else {
                    val why = runCatching { JSONObject(body).optString("error") }.getOrNull().orEmpty()
                    if (rc in listOf(400, 409, 500) && why.isNotEmpty()) say(name, why.replaceFirstChar { it.uppercase() })
                    else failed(name, rc)
                }
            }
        }
    }

    /** Ends a factory reset that the web settings asked for. */
    fun denyReset(name: String) = post(name, "/factory-reset/deny", JSONObject()) { refresh(name) }

    fun loadNetworks(name: String) = get(name, "/wifi") { body ->
        val arr = JSONObject(body).optJSONArray("networks") ?: JSONArray()
        networks.clear()
        for (i in 0 until arr.length()) networks += arr.getString(i)
    }

    fun setWifi(name: String, ssid: String, password: String) =
        post(name, "/wifi", JSONObject().put("ssid", ssid).put("password", password)) {
            store.savePassword(ssid, password)
            say(name, "Switching to $ssid")
        }

    fun restartService(name: String, service: String) =
        post(name, "/service/restart", JSONObject().put("name", service)) {
            say(name, "Restarted $service"); refresh(name)
        }

    /**
     * Restart or shutdown the streamer acknowledged, by name: "reboot" or
     * "shutdown". Cleared once a restarted streamer answers again, when a
     * shut-down one comes back on, or after a few minutes regardless.
     */
    val powerAction = mutableStateMapOf<String, String>()
    private val sawDown = mutableSetOf<String>()

    /** Whether the selected streamer is signed in to Qobuz (null until loaded). */
    var qobuzSignedIn by mutableStateOf<Boolean?>(null); private set
    /** Qobuz's sign-in page; it hands the login straight to the streamer. */
    var qobuzLink by mutableStateOf(""); private set
    /** Why there is no sign-in link ("Qobuz sign-in unavailable"), or "". */
    var qobuzUnavailable by mutableStateOf(""); private set

    fun loadQobuz(name: String) { if (BuildConfig.QOBUZ) get(name, "/qobuz") { body ->
        val j = JSONObject(body)
        qobuzLink = j.optString("link")
        qobuzUnavailable = j.optString("unavailable")
        // Signed out with neither a link nor a reason: Qobuz isn't installed there, so no row.
        qobuzSignedIn = j.optBoolean("signedIn").takeIf { it || qobuzLink.isNotEmpty() || qobuzUnavailable.isNotEmpty() }
    } }

    /** Software updates on the selected streamer, or null when it predates them (no row then). */
    var updates by mutableStateOf<UpdateStatus?>(null); private set

    /** Silent: an older streamer answers 404 and gets no row. [reset] clears the row first (page opened). */
    fun loadUpdates(name: String, reset: Boolean = true) {
        if (reset) updates = null
        val o = online[name] ?: return
        io.execute {
            val (rc, body) = call(o, "GET", "/updates")
            val u = if (rc == 200) runCatching { UpdateStatus.parse(JSONObject(body)) }.getOrNull() else null
            main.post { if (rc == 200 || rc == 404 || reset) updates = u }
        }
    }

    /** "auto", "check" or "off"; the window, schedule and auto-restart are set in the web settings. */
    fun setUpdateMode(name: String, mode: String) =
        post(name, "/updates", JSONObject().put("mode", mode)) { loadUpdates(name, reset = false) }

    /** Update now: the streamer updates whatever the mode, window or schedule (it restarts if needed and allowed). */
    fun updateNow(name: String) = post(name, "/updates/run", JSONObject()) { loadUpdates(name, reset = false) }

    /** The selected streamer's optional volume control, or null when it predates it (no row then). */
    var volume by mutableStateOf<VolumeState?>(null); private set
    /** True while the switch is being changed: the streamer restarts mpd for it. */
    var volumeSwitching by mutableStateOf(false); private set

    /** Silent: an older streamer answers 404 and gets no row. [reset] clears the row first (page opened). */
    fun loadVolume(name: String, reset: Boolean = true) {
        if (reset) volume = null
        val o = online[name] ?: return
        io.execute {
            val (rc, body) = call(o, "GET", "/volume")
            val v = if (rc == 200) VolumeState.parse(body) else null
            main.post { if (selected == name && !volumeSwitching && (rc == 200 || rc == 404 || reset)) volume = v }
        }
    }

    /** Puts mpd's volume stage in, or takes it out of the data path (music playing below 100 is paused first). */
    fun setVolumeControl(name: String, on: Boolean) {
        val o = online[name] ?: return
        say(name, ""); busy = true; volumeSwitching = true
        io.execute {
            val (rc, body) = call(o, "POST", "/volume", JSONObject().put("enabled", on).toString())
            main.post {
                busy = false; volumeSwitching = false
                if (rc == 200) { if (selected == name) volume = VolumeState.parse(body) } else failed(name, rc)
            }
        }
    }

    /** [name]'s volume control (GET /volume), or after setting its [level]; null if it couldn't be asked. */
    suspend fun volume(name: String, level: Int? = null): VolumeState? {
        val o = online[name] ?: return null
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val (rc, body) = if (level == null) call(o, "GET", "/volume")
                else call(o, "POST", "/volume", JSONObject().put("level", level).toString())
            if (rc == 200) VolumeState.parse(body) else null
        }
    }

    /** Forgets the streamer's Qobuz login; it restarts upmpdcli. */
    fun signOutQobuz(name: String) = post(name, "/qobuz", JSONObject().put("signOut", true)) {
        qobuzSignedIn = false
        loadQobuz(name)
    }

    /** SIGN IN with no link yet: the streamer couldn't make one; say why and ask again. */
    fun qobuzSignInUnavailable(name: String) {
        say(name, qobuzUnavailable.ifEmpty { "Qobuz sign-in unavailable" })
        loadQobuz(name)
    }

    /** "shutdown" or "reboot". */
    fun command(name: String, action: String) = post(name, "/$action", JSONObject()) {
        say(name, "")
        powerAction[name] = action
        sawDown.remove(name)
        main.postDelayed({ if (powerAction[name] == action) { powerAction.remove(name); sawDown.remove(name) } }, 180_000)
        online[name]?.let { watchPowerDown(it, action, System.currentTimeMillis() + POWER_WATCH_MS) }
    }

    /**
     * After Shutdown or Restart, ask the streamer every couple of seconds until it
     * stops answering (it goes down within ~10 s), instead of waiting for mDNS to
     * notice, which can take minutes. A shut-down streamer is then shown offline
     * at once; a restarting one keeps "Restarting…" until it answers again.
     */
    private fun watchPowerDown(o: Online, action: String, until: Long) {
        val name = o.name
        main.postDelayed({
            if (powerAction[name] != action || System.currentTimeMillis() > until) return@postDelayed
            io.execute {
                val (rc, _) = call(o, "GET", "/status")
                main.post {
                    if (powerAction[name] != action) return@post
                    if (rc == -1) {
                        if (action == "shutdown") {
                            pendingGone.remove(name)?.let { main.removeCallbacks(it) }
                            online.remove(name)
                            powerAction.remove(name); sawDown.remove(name)
                        } else sawDown += name
                    } else watchPowerDown(o, action, until)
                }
            }
        }, POWER_POLL_MS)
    }

    /** Paired streamers online now, other than [except], by name. */
    fun pairedOnline(except: String): List<Online> = online.values
        .filter { it.name != except && (it.paired == true || (it.paired == null && store.credentials(it.name) != null)) }
        .sortedBy { it.name }

    /** Whether [name] is signed in to Qobuz (GET /qobuz); null if it couldn't be asked. */
    suspend fun qobuzSignedIn(name: String): Boolean? {
        val o = online[name] ?: return null
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val (rc, body) = call(o, "GET", "/qobuz")
            if (rc == 200) runCatching { JSONObject(body).optBoolean("signedIn") }.getOrNull() else null
        }
    }

    /** Where the streamer's player and libraries are (GET /music), or null. */
    suspend fun music(name: String, fresh: Boolean = false): JSONObject? {
        val o = online[name] ?: return null
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val (rc, body) = call(o, "GET", if (fresh) "/music?fresh=1" else "/music")
            if (rc == 200) runCatching { JSONObject(body) }.getOrNull() else null
        }
    }

    /** {rate, bits, owner} of the sound card's open stream ({} when idle); null if unreachable. */
    suspend fun output(name: String): JSONObject? {
        val o = online[name] ?: return null
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val (rc, body) = call(o, "GET", "/output")
            if (rc == 200) runCatching { JSONObject(body) }.getOrNull() else null
        }
    }

    /** The streamer's whole lists for a library: GET /library (see mucstream_control); null if none. */
    suspend fun library(name: String, udn: String, list: String? = null, have: String = ""): JSONObject? {
        val o = online[name] ?: return null
        var path = "/library?udn=" + java.net.URLEncoder.encode(udn, "UTF-8")
        if (list != null) path += "&list=" + java.net.URLEncoder.encode(list, "UTF-8") + "&v=" + java.net.URLEncoder.encode(have, "UTF-8")
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val (rc, body) = call(o, "GET", path)
            if (rc == 200) runCatching { JSONObject(body) }.getOrNull() else null
        }
    }

    /** The streamer's favorites (GET /favorites), or after an edit ([what]: add, remove, move). {error} when it
     *  refused the edit; null if unreachable, or too old to have them. */
    suspend fun favorites(name: String, what: String? = null, body: JSONObject? = null): JSONObject? {
        val o = online[name] ?: return null
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val (rc, text) = if (what == null) call(o, "GET", "/favorites") else call(o, "POST", "/favorites/$what", body.toString())
            if (rc == 200 || what != null && rc >= 400) runCatching { JSONObject(text) }.getOrNull() else null
        }
    }

    /** Instant search in the streamer's index of a library; null if it has none for it. */
    suspend fun search(name: String, udn: String, q: String): JSONObject? {
        val o = online[name] ?: return null
        val path = "/search?udn=" + java.net.URLEncoder.encode(udn, "UTF-8") + "&q=" + java.net.URLEncoder.encode(q, "UTF-8")
        return kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val (rc, body) = call(o, "GET", path)
            if (rc == 200) runCatching { JSONObject(body) }.getOrNull() else null
        }
    }

    private fun get(name: String, path: String, onOk: (String) -> Unit) {
        val o = online[name] ?: return
        io.execute {
            val (rc, body) = call(o, "GET", path)
            main.post { if (rc == 200) runCatching { onOk(body) } else failed(name, rc) }
        }
    }

    private fun post(name: String, path: String, json: JSONObject, onOk: () -> Unit) {
        val o = online[name] ?: return
        say(name, ""); busy = true
        io.execute {
            val (rc, _) = call(o, "POST", path, json.toString())
            main.post {
                busy = false
                if (rc in 200..299) onOk() else failed(name, rc)
            }
        }
    }

    private fun failed(name: String, rc: Int) {
        say(name, when (rc) {
            401 -> "Not paired"
            -2 -> "This isn't the streamer you paired with"
            // An older streamer doesn't know the route (factory reset, identify, rename, libraries).
            404 -> "Update $name first: its software can't do this yet"
            -1 -> "Couldn't reach $name"
            else -> "$name couldn't do it (error $rc)"
        })
        if (rc == 401) online[name]?.let { online[name] = it.copy(paired = false) }
    }

    // -------------------------------------------------------------- TLS

    /** Returns (HTTP status, body); -1 if unreachable, -2 if the server failed the CA check. */
    private fun call(o: Online, method: String, path: String, body: String = "", pairing: Boolean = false): Pair<Int, String> {
        val creds = store.credentials(o.name)
        val trust = PinnedTrust(creds?.second, store.pinnedCa(o.name))
        return try {
            val ctx = SSLContext.getInstance("TLS")
            ctx.init(if (creds != null && !pairing) arrayOf(PhoneKeys(creds.first)) else null, arrayOf(trust), null)
            val host = o.host.hostAddress!!.substringBefore('%')
            val h = if (o.host is Inet6Address) "[$host]" else host
            val conn = URL("https://$h:${o.port}$path").openConnection() as HttpsURLConnection
            conn.sslSocketFactory = ctx.socketFactory
            // Trust comes from the pinned CA, not the name: streamers are reached by IP.
            conn.hostnameVerifier = javax.net.ssl.HostnameVerifier { _, _ -> true }
            conn.connectTimeout = 4000; conn.readTimeout = 15000
            conn.requestMethod = method
            if (method == "POST") {
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.outputStream.use { it.write(body.toByteArray()) }
            }
            val code = conn.responseCode
            val text = runCatching { (if (code < 400) conn.inputStream else conn.errorStream)?.bufferedReader()?.readText() }
                .getOrNull().orEmpty()
            conn.disconnect()
            code to text
        } catch (e: Exception) {
            if (trust.rejected) -2 to "" else -1 to ""
        }
    }

    /** Accepts only a server certificate signed by this streamer's CA. */
    private class PinnedTrust(caDer: ByteArray?, private val pinnedFingerprint: String?) : X509TrustManager {
        private val ca: X509Certificate? = caDer?.let { parse(it) }
        @Volatile var rejected = false

        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
            val leaf = chain.firstOrNull() ?: fail()
            val caCert = ca
            when {
                caCert != null -> runCatching { leaf.verify(caCert.publicKey) }.onFailure { fail() }
                pinnedFingerprint != null -> {
                    // First pairing after Bluetooth setup: the CA the server sends
                    // must be the one the streamer reported over Bluetooth.
                    val sent = chain.getOrNull(1) ?: fail()
                    if (!sha256(sent.encoded).equals(pinnedFingerprint, ignoreCase = true)) fail()
                    runCatching { leaf.verify(sent.publicKey) }.onFailure { fail() }
                }
                else -> Unit // Pairing over Wi-Fi only: trust on first use, then pinned.
            }
        }

        private fun fail(): Nothing { rejected = true; throw CertificateException("not this streamer") }
        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = throw CertificateException()
        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
    }

    /** Presents this phone's keystore key and the certificate the streamer issued for it. */
    private inner class PhoneKeys(certDer: ByteArray) : X509ExtendedKeyManager() {
        private val chain = arrayOf(parse(certDer))
        override fun chooseClientAlias(keyType: Array<out String>?, issuers: Array<out Principal>?, socket: Socket?) = ALIAS
        override fun chooseEngineClientAlias(keyType: Array<out String>?, issuers: Array<out Principal>?, engine: SSLEngine?) = ALIAS
        override fun getCertificateChain(alias: String?) = chain
        override fun getPrivateKey(alias: String?): PrivateKey = store.phoneKeyPair().private
        override fun getClientAliases(keyType: String?, issuers: Array<out Principal>?) = arrayOf(ALIAS)
        override fun chooseServerAlias(keyType: String?, issuers: Array<out Principal>?, socket: Socket?) = null
        override fun getServerAliases(keyType: String?, issuers: Array<out Principal>?) = null
    }

    companion object {
        const val TYPE = "_mucstream._tcp"
        /** avahi's name after a conflict: "<host>-2", "<host>-3", ... */
        val RENAMED = Regex("^(.+)-([2-9]|[1-9][0-9]+)$")
        private const val GONE_DELAY_MS = 8_000L
        const val NET_WINDOW = 300
        /** Key in [net] for mpd playback. */
        const val MPD = "_mpd"
        private const val PROBE_MS = 15_000L
        private const val POWER_POLL_MS = 2_000L
        private const val POWER_WATCH_MS = 90_000L
        private const val ALIAS = "phone"
        /** How long the "Resetting" screen shows after a factory reset started. */
        private const val RESET_SCREEN_MS = 20_000L
        /** The host of a description URL, for a library with no name yet (offline). */
        fun hostOf(location: String) = runCatching { URL(location).host }.getOrNull()?.ifEmpty { null } ?: location
        fun sha256(b: ByteArray) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) }
        private fun parse(der: ByteArray) =
            CertificateFactory.getInstance("X.509").generateCertificate(der.inputStream()) as X509Certificate
    }
}

/**
 * A streamer's software updates (GET /updates, mucstream_update.py). [level] is how much is waiting:
 * none, routine, security, or overdue (security updates waiting over 30 days); the app colours its dot by it.
 */
data class UpdateStatus(
    val mode: String, val level: String, val running: Boolean, val pending: Int, val securityPending: Int,
    val waiting: String, val result: String, val checked: Boolean,
) {
    val summary: String get() = when {
        running -> "Updating"
        "failed" in result -> result.replaceFirstChar { it.uppercase() }
        pending > 0 && waiting == "playing" -> "$pending waiting · after playback"
        pending > 0 -> "$pending waiting" + if (securityPending > 0) " · $securityPending security" else ""
        checked -> "Up to date"
        else -> "Not checked yet"
    }

    /** The dot: "updating" (brass, blinking) while a run is going, "failed" (red) after a failed run, else [level]. */
    val dot: String get() = when {
        running -> "updating"
        "failed" in result -> "failed"
        else -> level
    }

    companion object {
        val MODES = linkedMapOf("auto" to "Automatic", "check" to "Check only", "off" to "Off")

        fun parse(j: JSONObject) = UpdateStatus(
            mode = j.optJSONObject("settings")?.optString("mode").orEmpty().ifEmpty { "auto" },
            level = j.optString("level", "none"), running = j.optBoolean("running"),
            pending = j.optInt("pending"), securityPending = j.optInt("securityPending"),
            waiting = j.optString("waiting"), result = j.optString("result"),
            checked = !j.isNull("lastCheck"),
        )
    }
}
