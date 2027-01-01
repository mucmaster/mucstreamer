package com.mucstream.provision

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertSame
import org.junit.Test

/** Going back in the library returns to the list's place; opening something starts it at its top. */
class PlacesTest {
    private fun folder(id: String) = Entry(id, "0", id, "object.container.album.musicAlbum", true)

    @Test fun back_returns_to_the_same_place() {
        val nav = LibraryNav()
        nav.enter(folder("albums"))
        val albums = nav.places.of(nav.stack.size)
        nav.enter(folder("one"))
        val one = nav.places.of(nav.stack.size)
        assertNotSame(albums, one)
        nav.back()
        assertEquals("albums", nav.stack.last().id)
        assertSame(albums, nav.places.of(nav.stack.size))
        nav.enter(folder("two"))
        assertNotSame(one, nav.places.of(nav.stack.size))
    }

    @Test fun dropbox_too() {
        val nav = DropboxNav()
        val top = nav.places.of(0)
        nav.enter(DbItem("/a", "a", true))
        val a = nav.places.of(1)
        nav.back()
        assertSame(top, nav.places.of(nav.stack.size))
        nav.enter(DbItem("/b", "b", true))
        assertNotSame(a, nav.places.of(1))
    }
}
