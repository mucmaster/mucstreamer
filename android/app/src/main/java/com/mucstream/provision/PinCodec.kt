package com.mucstream.provision

import java.security.MessageDigest

/**
 * Decodes the setup PIN the streamer puts in its advert. This is
 * obfuscation, not encryption: it must match encode_pin() in
 * src/mucstream/mucstream_provision.py.
 */
object PinCodec {
    const val MANUFACTURER_ID = 0xFFFF
    private val KEY_PREFIX = "mucstream-provision-pin:".toByteArray()

    private fun sha256(vararg parts: ByteArray): ByteArray =
        MessageDigest.getInstance("SHA-256").run { parts.forEach { update(it) }; digest() }

    /** Returns the 6-digit PIN, or null if the data doesn't decode for this address. */
    fun decode(data: ByteArray?, mac: String): String? {
        if (data == null || data.size != 4) return null
        val macBytes = mac.split(":").map { it.toInt(16).toByte() }.toByteArray()
        if (macBytes.size != 6) return null
        val key = sha256(KEY_PREFIX, macBytes)
        val plain = ByteArray(4) { (data[it].toInt() xor key[it].toInt()).toByte() }
        val pin3 = plain.copyOfRange(0, 3)
        if (sha256(key, pin3)[0] != plain[3]) return null
        val pin = ((pin3[0].toInt() and 0xff) shl 16) or
            ((pin3[1].toInt() and 0xff) shl 8) or (pin3[2].toInt() and 0xff)
        if (pin > 999_999) return null
        return "%06d".format(pin)
    }
}
