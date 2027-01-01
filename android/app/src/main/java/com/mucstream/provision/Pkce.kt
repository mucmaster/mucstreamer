package com.mucstream.provision

import java.security.MessageDigest
import java.security.SecureRandom

/** PKCE helpers (RFC 7636), for the Dropbox sign-in. */
object Pkce {
    private val rng = SecureRandom()
    private fun b64(b: ByteArray) = java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(b)
    fun random(bytes: Int): String = b64(ByteArray(bytes).also { rng.nextBytes(it) })
    fun challenge(verifier: String): String = b64(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII)))
}
