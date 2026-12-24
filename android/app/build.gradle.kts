plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

// One version for the app and the Pi package: the newest annotated release tag vX.Y.Z before this
// commit, in the same form as the .deb's version (scripts/version.py):
//   on the tag        1.29.0
//   3 commits after   1.29.0+git3.gabc1234
//   uncommitted work  ...+dirty
// No tag, or a shallow clone (tags may be missing): the build stops rather than guess.
// A copy with no git (a release's mucstreamer-X.Y.Z-source.tar.gz) takes the version from the BUILD-INFO
// the tagged CI build put in it. GitHub's "Download ZIP" has neither, so it stops (BUILDING.md).
fun git(vararg args: String) = try {
    providers.exec {
        workingDir = rootProject.projectDir
        commandLine("git", *args)
        isIgnoreExitValue = true
    }.standardOutput.asText.get().trim()
} catch (e: Exception) { "" }   // no git installed

val repoTop = rootProject.projectDir.parentFile.canonicalFile
val gitTop = git("rev-parse", "--show-toplevel")
val appVersionName: String = if (gitTop.isNotEmpty() && file(gitTop).canonicalFile == repoTop) {
    if (git("rev-parse", "--is-shallow-repository") == "true")
        throw GradleException("Shallow clone: release tags may be missing. Fetch full history (CI: actions/checkout fetch-depth: 0).")
    val describe = git("describe", "--long", "--abbrev=7", "--dirty", "--match", "v[0-9]*")
    val tagged = Regex("""^v(\d+)\.(\d+)\.(\d+)-(\d+)-g([0-9a-f]+)(-dirty)?$""").matchEntire(describe)
        ?: throw GradleException("No annotated release tag vX.Y.Z before this commit (git describe: '$describe'). " +
            "Releases are tagged on main: git tag -a vX.Y.Z -m 'Release X.Y.Z' && git push origin vX.Y.Z")
    val (major, minor, patch, since, commit) = tagged.destructured
    "$major.$minor.$patch" + (if (since != "0") "+git$since.g$commit" else "") +
        (if (tagged.groupValues[6].isNotEmpty()) "+dirty" else "")
} else {
    val info = providers.fileContents(rootProject.layout.projectDirectory.file("../BUILD-INFO")).asText.orNull
        ?: throw GradleException("This copy has no git history and no BUILD-INFO, so its version is unknown. " +
            "GitHub's \"Download ZIP\" and \"Source code\" archives can't be built: use a full git clone with tags, " +
            "or a release's mucstreamer-X.Y.Z-source.tar.gz (https://github.com/mucmaster/mucstreamer/releases).")
    Regex(""""version"\s*:\s*"([^"]*)"""").find(info)?.groupValues?.get(1)
        ?: throw GradleException("BUILD-INFO has no version")
}
val parsedVersion = Regex("""^(\d+)\.(\d+)\.(\d+)(?:\+git(\d+)\.g[0-9a-f]+)?(?:\+dirty)?$""").matchEntire(appVersionName)
    ?: throw GradleException("Version '$appVersionName' is not X.Y.Z[+gitN.g<commit>][+dirty]")
val (vMajor, vMinor, vPatch) = parsedVersion.destructured
val vSince = parsedVersion.groupValues[4].ifEmpty { "0" }
// Android needs a growing integer: 1.29.0 -> 1290000, 3 commits later 1290003 (capped at 99 per release).
val appVersionCode = vMajor.toInt() * 1_000_000 + vMinor.toInt() * 10_000 + vPatch.toInt() * 100 +
    minOf(vSince.toInt(), 99)

// CI names the APK after this: ./gradlew -q :app:printVersion
tasks.register("printVersion") {
    val v = appVersionName
    doLast { println(v) }
}

// Dropbox in the Library needs a Dropbox app's key (Dropbox App Console: scoped access,
// files.metadata.read and files.content.read, redirect URI mucstream://dropbox-callback). It is a public
// PKCE client: there is no app secret, and there must never be one. Give it as -PdropboxAppKey=... or the
// DROPBOX_APP_KEY environment variable; without it the app builds and works, with no Dropbox entry.
// Builders use their own Dropbox app: no key is kept in the source (BUILDING.md).
val dropboxAppKey = (providers.gradleProperty("dropboxAppKey").orNull
    ?: providers.environmentVariable("DROPBOX_APP_KEY").orNull ?: "").trim()
if (dropboxAppKey.isNotEmpty() && !Regex("[a-z0-9]{10,32}").matches(dropboxAppKey))
    throw GradleException("dropboxAppKey must be a Dropbox App key (lower-case letters and digits)")

// Qobuz is left out unless the build asks for it: -Pqobuz=1 or MUCSTREAMER_QOBUZ=1 (the same setting makes the
// mucstreamer-qobuz package). On: the status page's Qobuz sign-in, and docs/guide-qobuz.md in the guide.
// Never publish an app built with it (BUILDING.md, "Qobuz").
val qobuzSetting = (providers.gradleProperty("qobuz").orNull
    ?: providers.environmentVariable("MUCSTREAMER_QOBUZ").orNull ?: "").trim()
if (qobuzSetting !in listOf("", "0", "1")) throw GradleException("MUCSTREAMER_QOBUZ must be 1 or 0, not '$qobuzSetting'")
val withQobuz = qobuzSetting == "1"

// The in-app user guide is docs/user-guide.md itself (one source): the build copies it, and the app
// screenshots in docs/assets/app (the guide's pictures and the setup tour's, SetupTour.kt), into the APK's
// assets under guide/. Its line <!-- qobuz --> becomes docs/guide-qobuz.md in a build with Qobuz. A picture the guide names but docs/assets/ lacks stops the build.
abstract class GuideAssets : DefaultTask() {
    @get:InputFile abstract val guide: RegularFileProperty
    @get:InputFile abstract val qobuzGuide: RegularFileProperty
    @get:Input abstract val qobuz: Property<Boolean>
    @get:InputDirectory abstract val pictures: DirectoryProperty   // docs/assets: the guide's src="assets/..."
    @get:OutputDirectory abstract val out: DirectoryProperty

    @TaskAction fun copy() {
        val outDir = out.get().asFile.resolve("guide").apply { deleteRecursively(); mkdirs() }
        val source = guide.get().asFile.readText()
        val marker = "<!-- qobuz -->\n"
        if (source.split(marker).size != 2) throw GradleException("user-guide.md needs one line <!-- qobuz -->")
        val text = source.replace(marker, if (qobuz.get()) qobuzGuide.get().asFile.readText() else "")
        outDir.resolve("user-guide.md").writeText(text)
        Regex("""<img\s[^>]*src="([^"]+)"""").findAll(text).map { it.groupValues[1] }.toSet().forEach { src ->
            if (!src.startsWith("assets/") || src.contains(".."))
                throw GradleException("user-guide.md: picture '$src' must be under docs/assets/")
            val from = pictures.get().asFile.resolve(src.removePrefix("assets/"))
            if (!from.isFile) throw GradleException("user-guide.md shows '$src', which docs/assets/ doesn't have")
            from.copyTo(outDir.resolve(src), overwrite = true)
        }
        pictures.get().asFile.resolve("app").listFiles { f -> f.name.endsWith(".webp") }.orEmpty()
            .forEach { it.copyTo(outDir.resolve("assets/app/${it.name}"), overwrite = true) }
    }
}
val guideAssets = tasks.register<GuideAssets>("guideAssets") {
    guide.set(rootProject.layout.projectDirectory.file("../docs/user-guide.md"))
    qobuzGuide.set(rootProject.layout.projectDirectory.file("../docs/guide-qobuz.md"))
    qobuz.set(withQobuz)
    pictures.set(rootProject.layout.projectDirectory.dir("../docs/assets"))
    out.set(layout.buildDirectory.dir("generated/guide-assets"))
}
androidComponents {
    onVariants { variant -> variant.sources.assets?.addGeneratedSourceDirectory(guideAssets, GuideAssets::out) }
}

android {
    namespace = "com.mucstream.provision"
    compileSdk = 36

    defaultConfig {
        // The app's permanent ID on Android and in Google's developer registration: MUC's own domain,
        // mucbits.ca, reversed. Changing it makes a different app (uninstall, pair again). The Kotlin
        // namespace below is only the code's package and stays.
        applicationId = "ca.mucbits.mucstreamer"
        minSdk = 36          // Android 16
        targetSdk = 36
        versionCode = appVersionCode   // from the release tag (top of this file)
        versionName = appVersionName
        buildConfigField("String", "DROPBOX_APP_KEY", "\"$dropboxAppKey\"")
        buildConfigField("boolean", "QOBUZ", withQobuz.toString())
    }

    // CI signs with the stable key from the repository's secrets, so every
    // build installs over the last. Without them it falls back to the debug key.
    val releaseKey = System.getenv("SIGNING_KEYSTORE")?.let { file(it) }?.takeIf { it.exists() }
    signingConfigs {
        if (releaseKey != null) create("release") {
            storeFile = releaseKey
            storePassword = System.getenv("SIGNING_PASSWORD")
            keyAlias = System.getenv("SIGNING_ALIAS") ?: "mucstream"
            keyPassword = System.getenv("SIGNING_PASSWORD")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2025.06.01")
    implementation(composeBom)
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.activity:activity-compose:1.10.1")
    implementation("androidx.core:core-ktx:1.16.0")
    implementation("androidx.browser:browser:1.8.0")     // Custom Tabs for Dropbox sign-in
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20240303")  // real org.json in place of the Android stub
}
