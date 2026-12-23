package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class VolumeTest {
    @Test fun offHasNoLevel() = assertEquals(VolumeState(false, null), VolumeState.parse("""{"enabled": false, "level": null}"""))
    @Test fun onHasOne() = assertEquals(VolumeState(true, 30), VolumeState.parse("""{"enabled": true, "level": 30}"""))
    @Test fun onWhileMpdStarts() = assertEquals(VolumeState(true, null), VolumeState.parse("""{"enabled": true, "level": null}"""))
    @Test fun nonsense() = assertNull(VolumeState.parse("<html>"))
}
