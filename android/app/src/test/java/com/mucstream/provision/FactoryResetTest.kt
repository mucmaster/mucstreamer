package com.mucstream.provision

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class FactoryResetTest {
    @Test
    fun namesMustBeHostnames() {
        assertNull(nameProblem("lounge", "mucstreamer", emptyList()))
        assertNull(nameProblem("pi-5", "mucstreamer", emptyList()))
        assertNotNull(nameProblem("-lounge", "mucstreamer", emptyList()))
        assertNotNull(nameProblem("lounge_2", "mucstreamer", emptyList()))
        assertNotNull(nameProblem("", "mucstreamer", emptyList()))
        assertNotNull(nameProblem("a".repeat(64), "mucstreamer", emptyList()))
    }

    @Test
    fun namesInUseAreRefusedButTheCurrentOneIsFine() {
        assertNotNull(nameProblem("quintet", "mucstreamer", listOf("quintet", "triad")))
        assertNull(nameProblem("mucstreamer", "mucstreamer", listOf("mucstreamer")))
    }

    @Test
    fun resetAskParsesTheFirstRequest() {
        val st = JSONObject().put("reset", JSONArray().put(JSONObject().put("pin", "123456").put("name", "Firefox").put("address", "172.16.30.5")))
        assertEquals(ResetAsk("123456", "Firefox", "172.16.30.5"), ResetAsk.parse(st))
        assertNull(ResetAsk.parse(JSONObject()))
        assertNull(ResetAsk.parse(JSONObject().put("reset", JSONArray())))
        assertNull(ResetAsk.parse(null))
    }
}
