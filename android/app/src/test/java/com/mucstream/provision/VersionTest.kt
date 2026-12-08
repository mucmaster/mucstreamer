package com.mucstream.provision

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VersionTest {
    @Test fun comparesNumerically() {
        assertTrue(olderVersion("1.25", "1.26"))
        assertTrue(olderVersion("1.9", "1.10"))
        assertFalse(olderVersion("1.26", "1.26"))
        assertFalse(olderVersion("1.27", "1.26"))
        assertFalse(olderVersion("2.0", "1.99"))
    }

    @Test fun missingPartsCountAsZero() {
        assertFalse(olderVersion("1.26.0", "1.26"))
        assertTrue(olderVersion("1", "1.1"))
    }

    @Test fun gitDescribeVersions() {
        assertFalse(olderVersion("1.28", "1.28.0"))
        assertTrue(olderVersion("1.28", "1.29.0"))
        assertTrue(olderVersion("1.29.0", "1.29.0+git3.gabc1234"))
        assertTrue(olderVersion("1.29.0+git3.gabc1234", "1.29.0+git12.gdef5678"))
        assertTrue(olderVersion("1.29.0+git99.gabc1234", "1.29.1"))
        assertFalse(olderVersion("1.29.0+git3.gabc1234", "1.29.0"))
    }
}
