package com.mucstream.provision

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.compose.runtime.mutableStateListOf
import org.json.JSONArray
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * A streamer this phone has set up. [output] is its last reported GET /status "output"
 * ("spdif" or "analog"), kept so its row shows the right mark while it is offline.
 */
data class Streamer(val address: String, val name: String, val ssid: String?, val updated: Long, val output: String? = null)

/**
 * Remembers the streamers this phone has talked to (by Bluetooth address)
 * and the Wi-Fi passwords it has sent, encrypted with a key that never
 * leaves the phone's keystore.
 */
class StreamerStore(context: Context) {
    private val prefs = context.getSharedPreferences("streamers", Context.MODE_PRIVATE)

    /** Most recently used first. */
    val streamers = mutableStateListOf<Streamer>().apply { addAll(load()) }

    fun get(address: String): Streamer? = streamers.firstOrNull { it.address == address }

    fun remember(address: String, name: String? = null, ssid: String? = null) {
        val old = get(address)
        val s = Streamer(
            address,
            name ?: old?.name ?: "mucstream",
            ssid ?: old?.ssid,
            System.currentTimeMillis(),
            old?.output,
        )
        streamers.removeAll { it.address == address }
        streamers.add(0, s)
        save()
    }

    /**
     * Adds a streamer paired over Wi-Fi with a code (no Bluetooth setup from this
     * phone, e.g. a board without Bluetooth) so it is listed under My streamers.
     * It has no Bluetooth address, so it is keyed by "net:<hostname>".
     */
    fun rememberPaired(name: String) {
        if (streamers.any { it.name == name }) return
        streamers.add(Streamer("$NET_PREFIX$name", name, null, System.currentTimeMillis()))
        save()
    }

    /** Keeps the streamer's output type ("spdif"/"analog") for its mark; ignores blanks and unknown names. */
    fun rememberOutput(name: String, output: String?) {
        if (output.isNullOrEmpty()) return
        val i = streamers.indexOfFirst { it.name == name }
        if (i < 0 || streamers[i].output == output) return
        streamers[i] = streamers[i].copy(output = output)
        save()
    }

    fun forget(address: String) {
        get(address)?.let {
            forgetCredentials(it.name)
            prefs.edit().remove("pin-ca:${it.name}").remove("pending:${it.name}").apply()
        }
        streamers.removeAll { it.address == address }
        save()
    }

    /**
     * Forgets everything this phone keeps about the streamer called [name] (its rows, certificate,
     * pinned CA and pending pairing), as after a factory reset. Wi-Fi passwords belong to the
     * networks, not the streamer, so they stay.
     */
    fun forgetAll(name: String) {
        forgetCredentials(name)
        prefs.edit().remove("pin-ca:$name").remove("pending:$name").apply()
        streamers.removeAll { it.name == name }
        save()
    }

    /** The streamer [old] is now called [new]: its rows and its pairing follow the name. */
    fun rename(old: String, new: String) {
        if (old == new) return
        val e = prefs.edit()
        for (k in listOf("cert", "ca", "pin-ca")) {
            prefs.getString("$k:$old", null)?.let { e.putString("$k:$new", it) }
            e.remove("$k:$old")
        }
        if (prefs.contains("pending:$old")) e.putBoolean("pending:$new", prefs.getBoolean("pending:$old", false))
        e.remove("pending:$old").apply()
        for (i in streamers.indices) if (streamers[i].name == old) streamers[i] = streamers[i].copy(name = new)
        save()
    }

    private fun load(): List<Streamer> = runCatching {
        val arr = JSONArray(prefs.getString("list", "[]"))
        List(arr.length()) {
            val o = arr.getJSONObject(it)
            Streamer(o.getString("address"), o.getString("name"),
                o.optString("ssid").ifEmpty { null }, o.optLong("updated"),
                o.optString("output").ifEmpty { null })
        }
    }.getOrDefault(emptyList())

    private fun save() {
        val arr = JSONArray()
        streamers.forEach {
            arr.put(JSONObject().put("address", it.address).put("name", it.name)
                .put("ssid", it.ssid ?: "").put("updated", it.updated).put("output", it.output ?: ""))
        }
        prefs.edit().putString("list", arr.toString()).apply()
    }

    // ------------------------------------------------------ Wi-Fi passwords

    fun password(ssid: String): String? = readSecret("pw:$ssid")?.let { String(it) }

    fun savePassword(ssid: String, password: String) = writeSecret("pw:$ssid", password.toByteArray())

    // ------------------------------------------------------------- Spotify (removed)

    /** The app no longer signs in to Spotify: drop a sign-in an older version kept. */
    fun forgetSpotify() {
        if (prefs.contains("sp-refresh") || prefs.contains("sp-pending"))
            prefs.edit().remove("sp-refresh").remove("sp-pending").commit()
    }

    // ------------------------------------------------------------- Dropbox

    /** The Dropbox refresh token, encrypted like the Wi-Fi passwords; it never leaves the phone. */
    fun dropboxRefresh(): String? = readSecret("db-refresh")?.let { String(it) }
    fun saveDropboxRefresh(token: String?) {
        if (token == null) prefs.edit().remove("db-refresh").commit() else writeSecret("db-refresh", token.toByteArray())
    }

    /** A Dropbox App key given to this phone by link (mucstream://dropbox-key), for a build with none of its own.
     * Kept in the app's private data, so it survives updates; like everything else here it is not backed up. */
    fun dropboxKey(): String? = prefs.getString("db-key", null)
    fun saveDropboxKey(key: String?) {
        if (key == null) prefs.edit().remove("db-key").commit() else prefs.edit().putString("db-key", key).commit()
    }

    /** PKCE verifier and state while a Dropbox sign-in is open in the browser. */
    fun dropboxPending(): String? = readSecret("db-pending")?.let { String(it) }
    fun saveDropboxPending(json: String?) {
        if (json == null) prefs.edit().remove("db-pending").commit() else writeSecret("db-pending", json.toByteArray())
    }

    // ------------------------------------------- this phone's identity key

    /**
     * This phone's key pair, made once in the Android keystore; the private
     * half never leaves it. Each streamer's CA certifies the public half at
     * pairing, and the phone presents that certificate in mutual TLS.
     */
    @Synchronized
    fun phoneKeyPair(): java.security.KeyPair {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val priv = ks.getKey(PHONE_ALIAS, null) as? java.security.PrivateKey
        val cert = ks.getCertificate(PHONE_ALIAS)
        if (priv != null && cert != null) return java.security.KeyPair(cert.publicKey, priv)
        val gen = java.security.KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
        gen.initialize(
            KeyGenParameterSpec.Builder(PHONE_ALIAS, KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY)
                .setAlgorithmParameterSpec(java.security.spec.ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_NONE, KeyProperties.DIGEST_SHA256,
                    KeyProperties.DIGEST_SHA384, KeyProperties.DIGEST_SHA512)
                .build()
        )
        return gen.generateKeyPair()
    }

    /** Public key (SubjectPublicKeyInfo, base64) to send for certification. */
    fun phonePublicKey(): String = Base64.encodeToString(phoneKeyPair().public.encoded, Base64.NO_WRAP)

    // ------------------------------------- per-streamer certificates (by hostname)

    /** CA fingerprint the streamer reported over Bluetooth (sha256 hex), pinned for pairing. */
    fun pinnedCa(name: String): String? = prefs.getString("pin-ca:$name", null)
    fun pinCa(name: String, fingerprint: String) { prefs.edit().putString("pin-ca:$name", fingerprint).apply() }

    /** True after Bluetooth setup until the phone has collected its certificate. */
    fun pairPending(name: String) = prefs.getBoolean("pending:$name", false)
    fun setPairPending(name: String, pending: Boolean) { prefs.edit().putBoolean("pending:$name", pending).apply() }

    /** The phone's certificate and the streamer's CA certificate (DER). */
    fun credentials(name: String): Pair<ByteArray, ByteArray>? {
        val cert = prefs.getString("cert:$name", null) ?: return null
        val ca = prefs.getString("ca:$name", null) ?: return null
        return Base64.decode(cert, Base64.NO_WRAP) to Base64.decode(ca, Base64.NO_WRAP)
    }

    fun saveCredentials(name: String, cert: ByteArray, ca: ByteArray) {
        prefs.edit()
            .putString("cert:$name", Base64.encodeToString(cert, Base64.NO_WRAP))
            .putString("ca:$name", Base64.encodeToString(ca, Base64.NO_WRAP))
            .putBoolean("pending:$name", false)
            .apply()
    }

    fun forgetCredentials(name: String) {
        prefs.edit().remove("cert:$name").remove("ca:$name").apply()
    }

    private fun readSecret(name: String): ByteArray? = runCatching {
        val blob = prefs.getString(name, null) ?: return null
        val raw = Base64.decode(blob, Base64.NO_WRAP)
        val cipher = Cipher.getInstance(AES)
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw, 0, 12))
        cipher.doFinal(raw, 12, raw.size - 12)
    }.getOrNull()

    private fun writeSecret(name: String, value: ByteArray) {
        runCatching {
            val cipher = Cipher.getInstance(AES)
            cipher.init(Cipher.ENCRYPT_MODE, key())
            val blob = cipher.iv + cipher.doFinal(value)
            prefs.edit().putString(name, Base64.encodeToString(blob, Base64.NO_WRAP)).commit()
        }
    }

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build()
        )
        return gen.generateKey()
    }

    private companion object {
        const val AES = "AES/GCM/NoPadding"
        const val NET_PREFIX = "net:"
        const val KEY_ALIAS = "mucstream-wifi"
        const val PHONE_ALIAS = "mucstream-phone"
    }
}
