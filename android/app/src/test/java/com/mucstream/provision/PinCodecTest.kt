package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

// Vectors produced by encode_pin() in src/mucstream/mucstream_provision.py.
class PinCodecTest {
    private fun hex(s: String) = s.chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    @Test fun decodesPiVectors() {
        assertEquals("012345", PinCodec.decode(hex("831de8bd"), "DC:A6:32:01:02:03"))
        assertEquals("999999", PinCodec.decode(hex("8c6fee78"), "DC:A6:32:01:02:03"))
    }

    @Test fun rejectsWrongAddress() {
        assertNull(PinCodec.decode(hex("831de8bd"), "DC:A6:32:01:02:04"))
    }
}
