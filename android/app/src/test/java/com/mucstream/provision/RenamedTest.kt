package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** avahi's "-N" rename after a false conflict is matched back to the paired streamer's name. */
class RenamedTest {
    private fun base(s: String) = Remote.RENAMED.matchEntire(s)?.groupValues?.get(1)

    @Test fun avahiSuffixes() {
        assertEquals("kitchen", base("kitchen-2"))
        assertEquals("kitchen", base("kitchen-3"))
        assertEquals("my-pi", base("my-pi-12"))
    }

    @Test fun notARename() {
        assertNull(base("kitchen"))
        assertNull(base("kitchen-1"))
        assertNull(base("kitchen-02"))
        assertNull(base("pi-zero"))
        assertNull(base("-2"))
    }
}
