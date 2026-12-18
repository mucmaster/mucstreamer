package com.mucstream.provision

import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.net.wifi.WifiManager
import android.net.wifi.WifiNetworkSuggestion
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

object Uuids {
    val SERVICE: UUID = UUID.fromString("8f1d0001-6c2b-4c9e-9a3f-6d7563737472")
    val NETWORKS: UUID = UUID.fromString("8f1d0002-6c2b-4c9e-9a3f-6d7563737472")
    val CREDS: UUID = UUID.fromString("8f1d0003-6c2b-4c9e-9a3f-6d7563737472")
    val STATUS: UUID = UUID.fromString("8f1d0004-6c2b-4c9e-9a3f-6d7563737472")
    val NAME: UUID = UUID.fromString("8f1d0005-6c2b-4c9e-9a3f-6d7563737472")
    val COMMAND: UUID = UUID.fromString("8f1d0006-6c2b-4c9e-9a3f-6d7563737472")
    val CA: UUID = UUID.fromString("8f1d0007-6c2b-4c9e-9a3f-6d7563737472")
    val CCCD: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")
}

enum class Phase { Idle, Scanning, Connecting, Ready, Disconnected }

/** Seconds a streamer blinks for one tap of Identify. */
internal const val IDENTIFY_SECONDS = 30

/** A valid streamer name (hostname), as the streamer checks it. */
internal val STREAMER_NAME = Regex("^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")

/** Label for a streamer this phone has not set up yet, until it reports its hostname. */
private const val UNKNOWN_NAME = "New streamer"

/**
 * Talks to the MucStream provisioning GATT service. All Bluetooth permissions
 * are requested by the UI before any method here is called.
 */
@SuppressLint("MissingPermission")
class Provisioner(context: Context) {
    private val appContext = context.applicationContext
    private val adapter = appContext.getSystemService(BluetoothManager::class.java).adapter
    private val main = Handler(Looper.getMainLooper())
    private var gatt: BluetoothGatt? = null

    var phase by mutableStateOf(Phase.Idle); private set
    var message by mutableStateOf(""); private set
    var deviceStatus by mutableStateOf(""); private set
    val devices = mutableStateListOf<BluetoothDevice>()
    val networks = mutableStateListOf<String>()
    /** Setup PIN decoded from each streamer's advert, by address. */
    val pins = mutableStateMapOf<String, String>()

    /** Streamers set up from this phone, their networks and saved passwords. */
    val store = StreamerStore(appContext).also { it.forgetSpotify() }
    /** Streamers on the local network, and Wi-Fi commands to them. */
    val remote = Remote(appContext, store)
    /** The phone's Dropbox account (browsing; the streamer gets a temporary link per track). */
    val dropbox = Dropbox(appContext, store)
    private val wifi = appContext.getSystemService(WifiManager::class.java)

    // The Bluetooth name a phone sees is the adapter alias, which can differ
    // from the hostname; prefer the hostname learned over GATT. A streamer
    // this phone hasn't set up yet has neither, so it gets a neutral label
    // until it tells us its hostname (not a real hostname that could mislead).
    fun nameOf(device: BluetoothDevice): String =
        store.get(device.address)?.name
            ?: runCatching { device.name }.getOrNull() ?: UNKNOWN_NAME

    /** Saved password for a network, if this phone has sent one before. */
    fun savedPassword(ssid: String): String = store.password(ssid).orEmpty()

    /**
     * Offers a network to Android. Apps can't switch the phone's Wi-Fi
     * themselves; Android joins a suggested network when it is in range
     * and the user has allowed suggestions from this app.
     */
    fun suggestNetwork(ssid: String) {
        val pw = store.password(ssid) ?: return
        runCatching {
            val s = WifiNetworkSuggestion.Builder().setSsid(ssid).setWpa2Passphrase(pw).build()
            wifi.removeNetworkSuggestions(listOf(s))
            wifi.addNetworkSuggestions(listOf(s))
        }
    }

    private var lastPassword = ""
    private var connectedAddress = ""
    /** PIN of the streamer we are connected to, or "" if it couldn't be decoded. */
    var pin by mutableStateOf(""); private set
    /** Name of the streamer we connected to. */
    var deviceName by mutableStateOf(""); private set
    /** Network the streamer joined, once it reports success; null until then. */
    var joinedSsid by mutableStateOf<String?>(null); private set
    private var lastSentSsid = ""
    /** True while the GATT link to the streamer is up and ready. */
    var linked by mutableStateOf(false); private set
    /** True once the streamer has confirmed it is powering off. */
    var shuttingDown by mutableStateOf(false); private set
    private var lastPin = ""

    val bluetoothOn: Boolean get() = adapter?.isEnabled == true

    // ---------------------------------------------------------------- scan

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val data = result.scanRecord?.getManufacturerSpecificData(PinCodec.MANUFACTURER_ID)
            val decoded = PinCodec.decode(data, result.device.address)
            main.post {
                if (devices.none { it.address == result.device.address }) devices += result.device
                if (decoded != null) pins[result.device.address] = decoded
            }
        }

        override fun onScanFailed(errorCode: Int) {
            main.post { phase = Phase.Idle; message = "Scan failed" }
        }
    }

    fun startScan() {
        val scanner = adapter?.bluetoothLeScanner ?: run {
            message = "Bluetooth is off"; return
        }
        disconnect()
        devices.clear()
        pins.clear()
        phase = Phase.Scanning
        message = ""
        val filter = ScanFilter.Builder().setServiceUuid(ParcelUuid(Uuids.SERVICE)).build()
        val settings = ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build()
        scanner.startScan(listOf(filter), settings, scanCallback)
        main.postDelayed({ if (phase == Phase.Scanning) stopScan() }, 120_000)
    }

    private fun stopScan() {
        adapter?.bluetoothLeScanner?.stopScan(scanCallback)
        if (phase == Phase.Scanning) {
            phase = Phase.Idle
            message = ""
        }
    }

    // ------------------------------------------------------------- connect

    fun connect(device: BluetoothDevice) {
        mtu = 23
        pin = pins[device.address] ?: ""
        deviceName = nameOf(device)
        connectedAddress = device.address
        lastPin = pin
        linked = false
        shuttingDown = false
        joinedSsid = null
        adapter?.bluetoothLeScanner?.stopScan(scanCallback)
        phase = Phase.Connecting
        message = ""
        networks.clear()
        deviceStatus = ""
        // Drop any earlier attempt (e.g. one whose pairing prompt was
        // cancelled) so it can't hold the link and block this one.
        gatt?.let { it.disconnect(); it.close() }
        val g = device.connectGatt(appContext, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
        gatt = g
        main.postDelayed({
            if (gatt === g && phase == Phase.Connecting) {
                g.disconnect(); g.close(); gatt = null
                phase = Phase.Disconnected
                message = "Couldn't connect. Try again."
            }
        }, 25_000)
    }

    fun disconnect() {
        linked = false
        gatt?.disconnect()
        gatt?.close()
        gatt = null
        if (phase == Phase.Ready || phase == Phase.Connecting) phase = Phase.Idle
    }

    fun refreshNetworks() {
        val g = gatt ?: return
        g.getService(Uuids.SERVICE)?.getCharacteristic(Uuids.NETWORKS)?.let { g.readCharacteristic(it) }
    }

    private var mtu = 23
    private val pendingFrames = ArrayDeque<ByteArray>()

    /** Back to the start screen after a successful setup. */
    fun reset() {
        // Its Bluetooth setup closes once Wi-Fi works; a stale entry would
        // send the next tap down the Bluetooth path and fail.
        devices.removeAll { it.address == connectedAddress }
        disconnect()
        joinedSsid = null
        requestedName = ""
        identifying = false
        shuttingDown = false
        deviceStatus = ""
        message = ""
        phase = Phase.Idle
    }

    /** The name chosen in setup, sent with the Wi-Fi password; the streamer takes it before it joins. */
    private var requestedName = ""

    fun sendCredentials(ssid: String, password: String, pin: String, name: String = deviceName) {
        lastSentSsid = ssid
        lastPin = pin
        lastPassword = password
        requestedName = name.trim().lowercase()
        val payload = JSONObject().put("ssid", ssid).put("password", password).put("pin", pin)
            .put("pubkey", store.phonePublicKey())
        if (requestedName.isNotEmpty() && requestedName != deviceName) payload.put("name", requestedName)
        sendFramed(Uuids.CREDS, payload.toString().toByteArray())
    }

    /** True while the streamer blinks (Identify), as far as this phone knows. */
    var identifying by mutableStateOf(false); private set
    private val identifyOff = Runnable { identifying = false }

    /** Identify over Bluetooth: the streamer blinks its green light for 30 s ([on] false stops it). Needs the setup PIN. */
    fun identify(pin: String, on: Boolean = !identifying) {
        if (pin.isNotEmpty()) lastPin = pin
        if (lastPin.isEmpty()) return
        val payload = JSONObject().put("cmd", "identify").put("pin", lastPin).put("seconds", if (on) IDENTIFY_SECONDS else 0)
        sendFramed(Uuids.COMMAND, payload.toString().toByteArray())
        identifying = on
        main.removeCallbacks(identifyOff)
        if (on) main.postDelayed(identifyOff, IDENTIFY_SECONDS * 1000L)
    }

    /** Asks the streamer to power off. Needs the setup PIN. */
    fun shutdown(pin: String = lastPin) {
        if (pin.isNotEmpty()) lastPin = pin
        val payload = JSONObject().put("cmd", "shutdown").put("pin", lastPin).toString().toByteArray()
        sendFramed(Uuids.COMMAND, payload)
    }

    private var pendingTarget: UUID = Uuids.CREDS

    /**
     * Sends a payload as frames that each fit in one ATT write, so Android
     * never falls back to a long (prepared) write. Byte 0 of each frame is
     * 1 if more frames follow and 0 for the last one.
     */
    private fun sendFramed(target: UUID, payload: ByteArray) {
        pendingTarget = target
        val chunk = (mtu - 3 - 1).coerceAtLeast(1)
        pendingFrames.clear()
        val parts = payload.toList().chunked(chunk)
        parts.forEachIndexed { i, part ->
            val more: Byte = if (i < parts.lastIndex) 1 else 0
            pendingFrames.addLast(byteArrayOf(more) + part.toByteArray())
        }
        message = ""
        writeNextFrame()
    }

    private fun writeNextFrame() {
        val g = gatt ?: return
        val ch = g.getService(Uuids.SERVICE)?.getCharacteristic(pendingTarget) ?: return
        val frame = pendingFrames.removeFirstOrNull() ?: return
        val rc = g.writeCharacteristic(ch, frame, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT)
        if (rc != BluetoothStatusCodes.SUCCESS) {
            pendingFrames.clear()
            message = "Send failed"
        }
    }

    private val gattCallback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                g.requestMtu(517)
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                g.close()
                main.post {
                    if (gatt == g) gatt = null
                    linked = false
                    val wasConnected = deviceStatus.startsWith("connected")
                    phase = Phase.Disconnected
                    message = if (wasConnected || shuttingDown) "" else "Disconnected"
                }
            }
        }

        override fun onMtuChanged(g: BluetoothGatt, mtu: Int, status: Int) {
            if (status == BluetoothGatt.GATT_SUCCESS) main.post { this@Provisioner.mtu = mtu }
            g.discoverServices()
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            val statusChar = g.getService(Uuids.SERVICE)?.getCharacteristic(Uuids.STATUS)
            if (statusChar == null) {
                main.post { message = "Not a MUCstreamer" }
                g.disconnect()
                return
            }
            // Chain: enable status notifications -> read status -> read networks.
            g.setCharacteristicNotification(statusChar, true)
            val cccd = statusChar.getDescriptor(Uuids.CCCD)
            g.writeDescriptor(cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
        }

        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, status: Int) {
            g.readCharacteristic(d.characteristic)
        }

        override fun onCharacteristicRead(
            g: BluetoothGatt, ch: BluetoothGattCharacteristic, value: ByteArray, status: Int,
        ) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                main.post { message = "Read failed" }
                return
            }
            when (ch.uuid) {
                Uuids.STATUS -> {
                    main.post { deviceStatus = value.decodeToString() }
                    val nameChar = g.getService(Uuids.SERVICE)?.getCharacteristic(Uuids.NAME)
                    if (nameChar == null || !g.readCharacteristic(nameChar)) refreshNetworks()
                }
                Uuids.NAME -> {
                    val host = value.decodeToString().trim()
                    if (host.isNotEmpty()) main.post {
                        deviceName = host
                        store.remember(g.device.address, name = host)
                    }
                    val caChar = g.getService(Uuids.SERVICE)?.getCharacteristic(Uuids.CA)
                    if (caChar == null || !g.readCharacteristic(caChar)) refreshNetworks()
                }
                Uuids.CA -> {
                    // Fingerprint of the streamer's CA: the app pins it, so the
                    // first Wi-Fi connection can't be intercepted.
                    val fp = value.decodeToString().trim()
                    if (fp.length == 64) main.post { store.pinCa(deviceName, fp) }
                    refreshNetworks()
                }
                Uuids.NETWORKS -> {
                    val list = runCatching {
                        val arr = JSONArray(value.decodeToString())
                        List(arr.length()) { arr.getString(it) }
                    }.getOrDefault(emptyList())
                    main.post {
                        networks.clear(); networks += list
                        phase = Phase.Ready
                        linked = true
                        message = if (list.isEmpty()) "" else ""
                    }
                }
            }
        }

        override fun onCharacteristicChanged(
            g: BluetoothGatt, ch: BluetoothGattCharacteristic, value: ByteArray,
        ) {
            if (ch.uuid == Uuids.STATUS) main.post {
                deviceStatus = value.decodeToString()
                if (deviceStatus == "shutting down") shuttingDown = true
                if (deviceStatus.startsWith("connected")) {
                    // It took the name chosen in setup before joining: its CA pin and pairing follow the name.
                    if (requestedName.isNotEmpty() && requestedName != deviceName && deviceName != UNKNOWN_NAME) {
                        store.rename(deviceName, requestedName)
                        deviceName = requestedName
                    } else if (requestedName.isNotEmpty() && deviceName == UNKNOWN_NAME) deviceName = requestedName
                    identifying = false
                    val joined = deviceStatus.removePrefix("connected").removePrefix(": ").ifEmpty { lastSentSsid }
                    // Setup is over: the streamer closes Bluetooth now.
                    devices.removeAll { it.address == connectedAddress }
                    joinedSsid = joined
                    if (joined == lastSentSsid && lastPassword.isNotEmpty()) store.savePassword(joined, lastPassword)
                    lastPassword = ""
                    store.remember(connectedAddress, name = deviceName.takeIf { it != UNKNOWN_NAME }, ssid = joined)
                    // Collect this phone's certificate over Wi-Fi as soon as the
                    // streamer shows up there (it approved our key with the PIN).
                    if (store.credentials(deviceName) == null) store.setPairPending(deviceName, true)
                    suggestNetwork(joined)
                }
                message = when {
                    deviceStatus.startsWith("connected") -> ""
                    deviceStatus.startsWith("failed") && "name" in deviceStatus -> "Couldn't use that name. Try another."
                    deviceStatus.startsWith("failed") -> "Couldn't join. Check the password."
                    deviceStatus.startsWith("connecting") -> ""
                    else -> message
                }
            }
        }

        override fun onCharacteristicWrite(
            g: BluetoothGatt, ch: BluetoothGattCharacteristic, status: Int,
        ) {
            main.post {
                if (status == BluetoothGatt.GATT_INSUFFICIENT_AUTHORIZATION) {
                    pendingFrames.clear()
                    message = "Wrong PIN"
                } else if (status != BluetoothGatt.GATT_SUCCESS) {
                    pendingFrames.clear()
                    message = "Send failed"
                } else if (pendingFrames.isNotEmpty()) {
                    writeNextFrame()
                } else {
                    message = ""
                }
            }
        }
    }
}
