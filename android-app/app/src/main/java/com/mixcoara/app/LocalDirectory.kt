package com.mixcoara.app

import android.app.Application
import android.net.Uri
import android.os.Environment
import android.provider.DocumentsContract
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.Alignment
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Clear
import androidx.compose.material.icons.rounded.CloudUpload
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material.icons.rounded.UploadFile
import androidx.compose.material.icons.rounded.DriveFolderUpload
import androidx.compose.material3.Icon
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.chaquo.python.Python
import com.tlahuis.mixcoara.BuildConfig
import com.tlahuis.mixcoara.R
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import org.json.JSONObject
import java.io.File

data class DirectoryItem(
    val id: String,
    val parent: String,
    val name: String,
    val directory: Boolean,
    val size: Long,
    val mtime: Double = 0.0,
    val relPath: String = "",
)
data class LocalDuplicatePrompt(
    val existingNames: List<String>,
    val newFiles: Int,
    val deleteSource: Boolean,
    val sourcePath: String,
)
data class LocalDirectoryState(
    val session: String = "", val path: String = "", val parent: String = "",
    val crumbs: List<Pair<String, String>> = emptyList(), val entries: List<DirectoryItem> = emptyList(),
    val searchQuery: String = "", val searchResults: List<DirectoryItem> = emptyList(),
    val busy: Boolean = false, val message: String = "", val error: String = "", val recovery: String = "",
    val phase: String = "", val stage: String = "", val current: String = "",
    val done: Long = 0, val total: Long = 0, val files: Int = 0, val filesTotal: Int = 0,
    val biometric: Boolean = false,
    val duplicatePrompt: LocalDuplicatePrompt? = null,
)

class LocalDirectoryViewModel(application: Application) : AndroidViewModel(application) {
    private val mutable = MutableStateFlow(LocalDirectoryState())
    val state = mutable.asStateFlow()
    private var verifiedPassword: String? = null
    private var operation: String = ""
    private val recent = application.getSharedPreferences("mixcoara_local_directories", 0)

    init {
        // Una actualización reinicia el estado heredado de la versión anterior.
        DetectorDeVersion.huboActualizacion(application, BuildConfig.VERSION_CODE)
    }

    fun recentPaths(): List<String> = recent.getStringSet("paths", emptySet())!!.toList().sorted()
    fun reportError(text: String) { mutable.update { it.copy(error = text) } }
    fun dismissMessage() { mutable.update { it.copy(error = "", message = "") } }
    fun confirmRecovery() { mutable.update { it.copy(recovery = "") } }
    private fun call(action: String, data: JSONObject = JSONObject()): JSONObject {
        val json = JSONObject(Python.getInstance().getModule("mixcoara_local_vault").callAttr("dispatch", action, data.toString()).toString())
        if (!json.optBoolean("ok")) error(json.optString("message", "No se pudo completar la operación."))
        return json.optJSONObject("data") ?: JSONObject()
    }
    fun open(path: String, password: String, create: Boolean = false, recovery: String = "") {
        if (mutable.value.busy || mutable.value.session.isNotBlank()) return
        mutable.update { it.copy(busy = true, error = "", phase = "Abriendo bóveda local") }
        viewModelScope.launch {
            try {
                val actual = File(path.trim()).canonicalPath
                val data = withContext(Dispatchers.IO) {
                    when {
                        recovery.isNotBlank() -> call("recover", JSONObject().put("path", actual).put("recovery", recovery).put("new_password", password))
                        create -> call("create", JSONObject().put("path", actual).put("password", password))
                        else -> call("open", JSONObject().put("path", actual).put("password", password))
                    }
                }
                verifiedPassword = password
                val storedPath = data.getString("path")
                recent.edit().putStringSet("paths", recentPaths().toSet() + storedPath).apply()
                if (recovery.isNotBlank()) VaultBiometrics.remove(getApplication(), VaultBiometrics.localScope(storedPath))
                val sessionId = data.getString("session")
                val monitorStarted =
                    MixcoaraForegroundService.startInboxMonitoring(getApplication(), "local", sessionId)
                mutable.update { LocalDirectoryState(session = data.getString("session"), path = storedPath,
                    recovery = data.optString("recovery", ""), biometric = VaultBiometrics.has(getApplication(), VaultBiometrics.localScope(storedPath)),
                    error = if (monitorStarted) "" else "La bóveda se abrió, pero no se pudo iniciar su monitor de entrada.") }
                reload()
            } catch (e: Exception) { mutable.update { it.copy(busy = false, phase = "", error = e.message ?: "No se pudo abrir la bóveda local.") } }
        }
    }
    fun openWithFingerprint(activity: FragmentActivity, path: String) {
        if (mutable.value.busy) return
        val actual = runCatching { File(path.trim()).canonicalPath }.getOrElse { reportError("Ruta no válida."); return }
        VaultBiometrics.unlock(activity, VaultBiometrics.localScope(actual), { pass -> open(actual, pass) }, ::reportError)
    }
    fun setFingerprint(activity: FragmentActivity, enable: Boolean) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        val scope = VaultBiometrics.localScope(current.path)
        if (!enable) {
            VaultBiometrics.remove(activity, scope)
            mutable.update { it.copy(biometric = false) }
            return
        }
        val pass = verifiedPassword
        if (pass == null) { reportError("Bloquea y abre esta bóveda con su contraseña actual para activar la biometría."); return }
        VaultBiometrics.enroll(activity, scope, pass, {
            mutable.update { it.copy(biometric = true, message = "Biometría activada para esta bóveda local.") }
        }, ::reportError)
    }
    fun lock(after: () -> Unit = {}) {
        if (mutable.value.busy) return
        val sid = mutable.value.session
        if (sid.isBlank()) { after(); return }
        viewModelScope.launch {
            try {
                MixcoaraForegroundService.stopInboxMonitoring(getApplication(), "local", sid)
                val result = withContext(Dispatchers.IO) { bridge.closeLocalSession(sid) }
                if (!result.ok) error(result.message.ifBlank { "No se pudo detener el monitor de entrada." })
                verifiedPassword = null
                mutable.value = LocalDirectoryState()
                after()
            } catch (e: Exception) { reportError(e.message ?: "No se pudo bloquear.") }
        }
    }
    fun navigate(item: DirectoryItem) {
        if (!item.directory || mutable.value.busy) return
        mutable.update { it.copy(parent = item.id, crumbs = it.crumbs + (item.id to item.name)) }; reload()
    }
    fun up() {
        val crumbs = mutable.value.crumbs.dropLast(1)
        mutable.update { it.copy(parent = crumbs.lastOrNull()?.first ?: "", crumbs = crumbs) }; reload()
    }
    private suspend fun readEntries() {
        val current = mutable.value
        if (current.session.isBlank()) return
        val data = withContext(Dispatchers.IO) { call("list", JSONObject().put("sid", current.session).put("parent", current.parent)) }
        val array = data.getJSONArray("entries")
        val entries = (0 until array.length()).map { i ->
            val n = array.getJSONObject(i)
            DirectoryItem(
                n.getString("id"),
                n.getString("parent"),
                n.getString("name"),
                n.getBoolean("dir"),
                n.getLong("size"),
                n.optDouble("mtime", 0.0),
                n.optString("rel_path", ""),
            )
        }
        mutable.update { it.copy(entries = entries) }
    }
    fun search(query: String) {
        val current = mutable.value
        if (current.session.isBlank()) return
        val trimmed = query.trim()
        mutable.update { it.copy(searchQuery = query) }
        if (trimmed.isEmpty()) {
            mutable.update { it.copy(searchResults = emptyList()) }
            return
        }
        viewModelScope.launch {
            runCatching {
                val data = withContext(Dispatchers.IO) {
                    call("search", JSONObject().put("sid", current.session).put("query", trimmed))
                }
                val array = data.getJSONArray("entries")
                (0 until array.length()).map { i ->
                    val n = array.getJSONObject(i)
                    DirectoryItem(
                        n.getString("id"),
                        n.getString("parent"),
                        n.getString("name"),
                        n.getBoolean("dir"),
                        n.getLong("size"),
                        n.optDouble("mtime", 0.0),
                        n.optString("rel_path", ""),
                    )
                }
            }.onSuccess { results ->
                if (mutable.value.searchQuery.trim() == trimmed) {
                    mutable.update { it.copy(searchResults = results) }
                }
            }
        }
    }
    fun exportReport(onDone: (String) -> Unit) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        mutable.update { it.copy(busy = true, error = "", phase = "Generando reporte local") }
        viewModelScope.launch {
            try {
                val data = withContext(Dispatchers.IO) { call("report", JSONObject().put("sid", current.session)) }
                val path = data.optString("export_path", "")
                mutable.update { it.copy(busy = false, phase = "") }
                onDone(path)
            } catch (e: Exception) {
                mutable.update { it.copy(busy = false, phase = "", error = e.message ?: "No se pudo exportar el reporte local.") }
            }
        }
    }
    fun relocate(newParent: String, newName: String, onDone: (Boolean, String) -> Unit = { _, _ -> }) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        val parentClean = newParent.trim()
        val nameClean = newName.trim()
        if (parentClean.isEmpty() || nameClean.isEmpty()) {
            reportError("Indica la carpeta de destino y el nombre de la bóveda.")
            return
        }
        mutable.update { it.copy(busy = true, error = "", message = "", phase = "Moviendo bóveda local sin recifrar") }
        viewModelScope.launch {
            try {
                val data = withContext(Dispatchers.IO) {
                    call(
                        "relocate",
                        JSONObject()
                            .put("sid", current.session)
                            .put("new_parent", parentClean)
                            .put("new_name", nameClean),
                    )
                }
                val oldPath = data.optString("old_path", current.path)
                val newPath = data.getString("path")
                val updatedRecents = recentPaths().filterNot { it == oldPath }.toSet() + newPath
                recent.edit().putStringSet("paths", updatedRecents).apply()
                VaultBiometrics.remove(getApplication(), VaultBiometrics.localScope(oldPath))
                mutable.update {
                    it.copy(
                        path = newPath,
                        biometric = false,
                        busy = false,
                        phase = "",
                        message = "Directorio de la bóveda cambiado sin recifrar a:\n$newPath",
                    )
                }
                onDone(true, newPath)
            } catch (e: Exception) {
                val err = e.message ?: "No se pudo mover la bóveda local."
                mutable.update { it.copy(busy = false, phase = "", error = err) }
                onDone(false, err)
            }
        }
    }
    fun createFolder(name: String) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        val trimmed = name.trim()
        if (trimmed.isEmpty()) return
        viewModelScope.launch {
            runCatching {
                withContext(Dispatchers.IO) {
                    call("mkdir", JSONObject().put("sid", current.session).put("parent", current.parent).put("name", trimmed))
                }
                readEntries()
            }.onFailure { reportError(it.message ?: "No se pudo crear la carpeta.") }
        }
    }
    fun renameItem(item: DirectoryItem, newName: String) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        val trimmed = newName.trim()
        if (trimmed.isEmpty()) return
        viewModelScope.launch {
            runCatching {
                withContext(Dispatchers.IO) {
                    call("rename", JSONObject().put("sid", current.session).put("entry", item.id).put("new_name", trimmed))
                }
                readEntries()
                if (mutable.value.searchQuery.isNotBlank()) search(mutable.value.searchQuery)
            }.onFailure { reportError(it.message ?: "No se pudo renombrar.") }
        }
    }
    fun loadDirsForMove(onLoaded: (List<Pair<String, String>>) -> Unit) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        viewModelScope.launch {
            runCatching {
                val data = withContext(Dispatchers.IO) { call("list_dirs", JSONObject().put("sid", current.session)) }
                val arr = data.getJSONArray("dirs")
                (0 until arr.length()).map { i ->
                    val d = arr.getJSONObject(i)
                    d.getString("id") to d.getString("path")
                }
            }.onSuccess(onLoaded).onFailure { reportError(it.message ?: "No se pudieron listar las carpetas.") }
        }
    }
    fun moveItem(item: DirectoryItem, targetParent: String) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        viewModelScope.launch {
            runCatching {
                withContext(Dispatchers.IO) {
                    call("move", JSONObject().put("sid", current.session).put("entry", item.id).put("target_parent", targetParent))
                }
                readEntries()
                if (mutable.value.searchQuery.isNotBlank()) search(mutable.value.searchQuery)
            }.onFailure { reportError(it.message ?: "No se pudo mover el elemento.") }
        }
    }
    fun deleteItem(item: DirectoryItem) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        viewModelScope.launch {
            runCatching {
                withContext(Dispatchers.IO) {
                    call("delete", JSONObject().put("sid", current.session).put("entry", item.id))
                }
                readEntries()
                if (mutable.value.searchQuery.isNotBlank()) search(mutable.value.searchQuery)
            }.onFailure { reportError(it.message ?: "No se pudo borrar el elemento.") }
        }
    }
    fun reload() {
        if (mutable.value.busy || mutable.value.session.isBlank()) return
        viewModelScope.launch { runCatching { readEntries() }.onFailure { reportError(it.message ?: "No se pudo leer el directorio.") } }
    }
    fun dismissDuplicatePrompt() { mutable.update { it.copy(duplicatePrompt = null) } }
    fun confirmDuplicateImport(deleteSkipped: Boolean) {
        val prompt = mutable.value.duplicatePrompt ?: return
        mutable.update { it.copy(duplicatePrompt = null) }
        transfer("import", prompt.sourcePath, "", "", prompt.deleteSource, deleteSkipped)
    }
    fun importPath(path: String, deleteSource: Boolean = false) { checkAndImport(path, deleteSource) }
    fun importFile(path: String, deleteSource: Boolean = false) { checkAndImport(path, deleteSource) }
    private fun checkAndImport(path: String, deleteSource: Boolean) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        mutable.update {
            it.copy(
                busy = true,
                error = "",
                message = "",
                phase = "Mapeando selección",
                stage = "Analizando estructura en lotes de 50…",
                current = "",
                done = 0,
                total = 0,
                files = 0,
                filesTotal = 0,
            )
        }
        viewModelScope.launch {
            var backendFinished = false
            var checkResult: JSONObject? = null
            var wasCancelled = false
            try {
                val start = withContext(Dispatchers.IO) {
                    call(
                        "start",
                        JSONObject()
                            .put("sid", current.session)
                            .put("kind", "check_import")
                            .put("source", path.trim())
                            .put("parent", current.parent),
                    )
                }
                operation = start.getString("operation")
                while (true) {
                    delay(150)
                    val p = withContext(Dispatchers.IO) { call("poll", JSONObject().put("oid", operation)) }
                    val finished = p.optBoolean("finished")
                    backendFinished = finished
                    mutable.update {
                        it.copy(
                            phase = p.optString("phase").ifBlank { "Mapeando selección" },
                            stage = p.optString("stage"),
                            current = p.optString("current"),
                            files = p.optInt("files"),
                            filesTotal = p.optInt("files_total"),
                        )
                    }
                    if (finished) {
                        wasCancelled = p.optBoolean("cancel")
                        val errStr = p.optString("error")
                        if (!wasCancelled && errStr.isNotEmpty()) error(errStr)
                        checkResult = p.optJSONObject("result")
                        break
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                mutable.update {
                    it.copy(
                        busy = false,
                        phase = "",
                        stage = "",
                        current = "",
                        error = e.message ?: "No se pudo revisar el origen.",
                    )
                }
                return@launch
            } finally {
                withContext(NonCancellable) {
                    val oid = operation
                    if (oid.isNotBlank()) {
                        withContext(Dispatchers.IO) {
                            if (!backendFinished) {
                                runCatching { call("cancel", JSONObject().put("oid", oid)) }
                                var attempts = 0
                                while (!backendFinished && attempts < 200) {
                                    backendFinished = runCatching {
                                        call("poll", JSONObject().put("oid", oid)).optBoolean("finished")
                                    }.getOrDefault(false)
                                    if (!backendFinished) Thread.sleep(100)
                                    attempts++
                                }
                            }
                            runCatching { call("forget", JSONObject().put("oid", oid)) }
                        }
                    }
                    operation = ""
                }
            }
            mutable.update { it.copy(busy = false, phase = "", stage = "", current = "", files = 0, filesTotal = 0) }
            if (wasCancelled || checkResult == null) return@launch
            val arr = checkResult.optJSONArray("existing")
            val names = buildList {
                if (arr != null) {
                    for (i in 0 until arr.length()) {
                        val o = arr.optJSONObject(i)
                        val label = o?.optString("rel_path")?.ifBlank { o.optString("name") }.orEmpty()
                        if (label.isNotBlank()) add(label)
                    }
                }
            }
            val newFiles = checkResult.optInt("new_files", 0)
            if (names.isEmpty()) {
                transfer("import", path, "", "", deleteSource, false)
            } else {
                mutable.update {
                    it.copy(
                        duplicatePrompt = LocalDuplicatePrompt(
                            existingNames = names,
                            newFiles = newFiles,
                            deleteSource = deleteSource,
                            sourcePath = path,
                        ),
                    )
                }
            }
        }
    }
    fun export(item: DirectoryItem, directory: String) { transfer("export", "", item.id, directory, false, false) }
    private fun transfer(kind: String, source: String, entry: String, output: String, deleteSource: Boolean = false, deleteSkipped: Boolean = false) {
        val current = mutable.value
        if (current.busy || current.session.isBlank()) return
        mutable.update {
            it.copy(
                busy = true,
                error = "",
                message = "",
                phase = "Preparando",
                stage = "",
                done = 0,
                total = 0,
                files = 0,
                filesTotal = 0,
            )
        }
        viewModelScope.launch {
            var backendFinished = false
            try {
                MixcoaraForegroundService.update(getApplication(), "Bóveda local", "Preparando operación", -1)
                val start = withContext(Dispatchers.IO) { call("start", JSONObject().put("sid", current.session).put("kind", kind)
                    .put("source", source.trim()).put("parent", current.parent).put("entry", entry).put("output", output.trim())
                    .put("delete_source", deleteSource).put("delete_skipped", deleteSkipped)) }
                operation = start.getString("operation")
                var finished = false
                while (!finished) {
                    delay(200)
                    val p = withContext(Dispatchers.IO) { call("poll", JSONObject().put("oid", operation)) }
                    finished = p.optBoolean("finished")
                    backendFinished = finished
                    val total = p.optLong("total"); val done = p.optLong("done")
                    mutable.update {
                        it.copy(
                            phase = p.optString("phase"),
                            stage = p.optString("stage"),
                            current = p.optString("current"),
                            done = done,
                            total = total,
                            files = p.optInt("files"),
                            filesTotal = p.optInt("files_total"),
                        )
                    }
                    MixcoaraForegroundService.update(getApplication(), p.optString("phase"), p.optString("current").ifBlank { "Bóveda local" },
                        if (total > 0) ((done.toDouble() / total) * 100).toInt().coerceIn(0, 100) else -1)
                    if (finished) {
                        if (p.optString("error").isNotEmpty()) error(p.optString("error"))
                        mutable.update { it.copy(message = p.optJSONObject("result")?.optString("message") ?: "Operación terminada.") }
                    }
                }
                readEntries()
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) { reportError(e.message ?: "Falló la operación local.") }
            finally {
                withContext(NonCancellable) {
                    val oid = operation
                    if (oid.isNotBlank()) withContext(Dispatchers.IO) {
                        if (!backendFinished) {
                            runCatching { call("cancel", JSONObject().put("oid", oid)) }
                            var attempts = 0
                            while (!backendFinished && attempts < 300) {
                                backendFinished = runCatching { call("poll", JSONObject().put("oid", oid)).optBoolean("finished") }.getOrDefault(false)
                                if (!backendFinished) Thread.sleep(100)
                                attempts++
                            }
                        }
                        runCatching { call("forget", JSONObject().put("oid", oid)) }
                    }
                    operation = ""
                    runCatching { MixcoaraForegroundService.stop(getApplication()) }
                    mutable.update { it.copy(busy = false, phase = "", stage = "", current = "", files = 0, filesTotal = 0) }
                }
            }
        }
    }
    fun cancel() {
        val id = operation
        if (id.isNotBlank()) viewModelScope.launch(Dispatchers.IO) { runCatching { call("cancel", JSONObject().put("oid", id)) } }
    }
    override fun onCleared() {
        verifiedPassword = null
        val sid = mutable.value.session
        val oid = operation
        Thread {
            if (oid.isNotBlank()) {
                runCatching { call("cancel", JSONObject().put("oid", oid)) }
                repeat(300) {
                    val done = runCatching { call("poll", JSONObject().put("oid", oid)).optBoolean("finished") }.getOrDefault(true)
                    if (done) {
                        if (sid.isNotBlank() && !MixcoaraForegroundService.isMonitoring("local", sid)) {
                            runCatching { bridge.closeLocalSession(sid) }
                        }
                        return@Thread
                    }
                    Thread.sleep(100)
                }
            } else if (
                sid.isNotBlank() &&
                !MixcoaraForegroundService.isMonitoring("local", sid)
            ) {
                runCatching { bridge.closeLocalSession(sid) }
            }
        }.start()
        super.onCleared()
    }
}

/** Solo se resuelve el proveedor local primary, nunca un content:// arbitrario. */
internal fun localTreePath(uri: Uri): String {
    require(uri.authority == "com.android.externalstorage.documents") { "Selecciona una carpeta del almacenamiento interno, no un proveedor en la nube." }
    val id = DocumentsContract.getTreeDocumentId(uri)
    val parts = id.split(":", limit = 2)
    require(parts.size == 2 && parts[0] == "primary") { "Por ahora las bóvedas locales usan el almacenamiento interno principal. Para otra ubicación usa una ruta local accesible." }
    val base = Environment.getExternalStorageDirectory().canonicalFile
    val result = File(base, parts[1]).canonicalFile
    require(result == base || result.path.startsWith(base.path + File.separator)) { "Ruta local no válida." }
    require(result.isDirectory) { "La carpeta no es accesible. Revisa el permiso de archivos." }
    return result.path
}

/** Resuelve un documento individual (no un árbol) a su ruta en el almacenamiento interno. */
internal fun localFilePath(uri: Uri): String {
    require(uri.authority == "com.android.externalstorage.documents") { "Selecciona un archivo del almacenamiento interno, no un proveedor en la nube." }
    val id = DocumentsContract.getDocumentId(uri)
    val parts = id.split(":", limit = 2)
    require(parts.size == 2 && parts[0] == "primary") { "Por ahora la bóveda local solo importa archivos del almacenamiento interno principal." }
    val base = Environment.getExternalStorageDirectory().canonicalFile
    val result = File(base, parts[1]).canonicalFile
    require(result.path.startsWith(base.path + File.separator)) { "Ruta local no válida." }
    require(result.isFile) { "El archivo no es accesible. Revisa el permiso de archivos." }
    return result.path
}

@Composable
private fun LocalPassword(value: String, onChange: (String) -> Unit, label: String) {
    OutlinedTextField(value = value, onValueChange = onChange, label = { Text(label) },
        visualTransformation = PasswordVisualTransformation(), singleLine = true, modifier = Modifier.fillMaxWidth())
}

@Composable
fun LocalDirectoryScreen(
    activity: FragmentActivity,
    onExit: (() -> Unit)? = null,
    legacyContent: (@Composable () -> Unit)? = null,
    cloudViewModel: MixcoaraViewModel? = null,
) {
    val model: LocalDirectoryViewModel = viewModel()
    val state by model.state.collectAsStateWithLifecycle()
    val cloudState = cloudViewModel?.state?.collectAsStateWithLifecycle()?.value
    var showSendToCloudDialog by remember { mutableStateOf(false) }
    var sendCloudMode by remember { mutableStateOf("raw") }
    var sendCloudFolderName by remember { mutableStateOf("") }
    var selectedPath by remember { mutableStateOf("") }
    var creating by remember { mutableStateOf(false) }
    var recovering by remember { mutableStateOf(false) }
    var showDialog by remember { mutableStateOf(false) }
    var password by remember { mutableStateOf("") }
    var repeatPassword by remember { mutableStateOf("") }
    var recovery by remember { mutableStateOf("") }
    var newName by remember { mutableStateOf("MiBovedaLocal") }
    var manualPath by remember { mutableStateOf("") }
    var importPath by remember { mutableStateOf("") }
    var importKind by remember { mutableStateOf<String?>(null) }
    var importDeleteSource by remember { mutableStateOf(false) }
    var pendingImportDelete by remember { mutableStateOf(false) }
    var contentVisible by rememberSaveable { mutableStateOf(false) }
    var showManualLocation by rememberSaveable { mutableStateOf(false) }
    var showBiometricOffer by remember { mutableStateOf(false) }

    // Botón atrás dentro de la bóveda local: no interrumpe transferencias en curso.
    // Si hay carpetas navegadas sube un nivel; en la raíz vuelve a Inicio.
    BackHandler(enabled = state.session.isNotBlank() && !state.busy) {
        if (state.crumbs.isNotEmpty()) {
            model.up()
        } else {
            onExit?.invoke()
        }
    }

    LaunchedEffect(state.session, state.path) {
        contentVisible = false
        showBiometricOffer = state.session.isNotBlank() &&
            VaultBiometrics.shouldOffer(activity, VaultBiometrics.localScope(state.path))
    }
    var exportItem by remember { mutableStateOf<DirectoryItem?>(null) }
    var exporting by remember { mutableStateOf<DirectoryItem?>(null) }
    var exportPath by remember { mutableStateOf(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS).resolve("Mixcoara/Descifrados").absolutePath) }
    var showNewFolderDialog by remember { mutableStateOf(false) }
    var newFolderName by remember { mutableStateOf("") }
    var renamingItem by remember { mutableStateOf<DirectoryItem?>(null) }
    var renameText by remember { mutableStateOf("") }
    var movingItem by remember { mutableStateOf<DirectoryItem?>(null) }
    var moveDirs by remember { mutableStateOf<List<Pair<String, String>>>(emptyList()) }
    var deletingItem by remember { mutableStateOf<DirectoryItem?>(null) }
    var legacy by remember { mutableStateOf(false) }
    fun pathResult(uri: Uri?, action: (String) -> Unit) {
        if (uri != null) runCatching { localTreePath(uri) }.onSuccess(action).onFailure { model.reportError(it.message ?: "No se pudo acceder a la carpeta.") }
    }
    val vaultPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        pathResult(uri) { selectedPath = it; password = ""; repeatPassword = ""; recovery = ""; showDialog = true }
    }
    val importPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        pathResult(uri) { model.importPath(it, pendingImportDelete) }
    }
    val importFilePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) runCatching { localFilePath(uri) }
            .onSuccess { model.importFile(it, pendingImportDelete) }
            .onFailure { model.reportError(it.message ?: "No se pudo acceder al archivo.") }
    }
    val exportPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        val chosen = exportItem; exportItem = null
        if (chosen != null) pathResult(uri) { model.export(chosen, it) }
    }
    if (showBiometricOffer && state.session.isNotBlank() && state.recovery.isBlank()) {
        val scope = VaultBiometrics.localScope(state.path)
        AlertDialog(
            onDismissRequest = {
                VaultBiometrics.markOffered(activity, scope)
                showBiometricOffer = false
            },
            title = { Text("¿Activar acceso biométrico?") },
            text = { Text("¿Quieres usar huella o reconocimiento facial compatible con Android para abrir esta bóveda local? La contraseña permanece protegida con Android Keystore. Podrás modificarlo después en Configuración.") },
            confirmButton = {
                Button(onClick = {
                    VaultBiometrics.markOffered(activity, scope)
                    showBiometricOffer = false
                    model.setFingerprint(activity, true)
                }) { Text("Activar biometría") }
            },
            dismissButton = {
                TextButton(onClick = {
                    VaultBiometrics.markOffered(activity, scope)
                    showBiometricOffer = false
                }) { Text("Ahora no") }
            },
        )
    }
    importKind?.let { kind ->
        AlertDialog(
            onDismissRequest = { importKind = null; importPath = ""; importDeleteSource = false },
            title = { Text(if (kind == "file") "Añadir archivo a la bóveda local" else "Añadir carpeta a la bóveda local") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Text("El contenido se cifrará dentro de la carpeta actual de la bóveda.")
                    OutlinedButton(onClick = {
                        pendingImportDelete = importDeleteSource
                        importKind = null
                        importDeleteSource = false
                        if (kind == "file") importFilePicker.launch(arrayOf("*/*")) else importPicker.launch(null)
                    }, modifier = Modifier.fillMaxWidth()) {
                        Text(if (kind == "file") "Seleccionar archivo" else "Seleccionar carpeta")
                    }
                    OutlinedTextField(
                        value = importPath, onValueChange = { importPath = it },
                        label = { Text("O escribe una ruta local") },
                        singleLine = true, modifier = Modifier.fillMaxWidth(),
                    )
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Checkbox(checked = importDeleteSource, onCheckedChange = { importDeleteSource = it })
                        Text("Destruir (eliminar) el original tras cifrar correctamente", style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = {
                Button(enabled = importPath.isNotBlank(), onClick = {
                    val path = importPath.trim()
                    val deleteOrig = importDeleteSource
                    importKind = null
                    importPath = ""
                    importDeleteSource = false
                    val source = File(path)
                    if ((kind == "file" && source.isFile) || (kind == "folder" && source.isDirectory)) {
                        model.importPath(source.path, deleteOrig)
                    } else model.reportError("Selecciona una ruta de ${if (kind == "file") "archivo" else "carpeta"} existente.")
                }) { Text("Importar ruta") }
            },
            dismissButton = { TextButton(onClick = { importKind = null; importPath = ""; importDeleteSource = false }) { Text("Cancelar") } },
        )
    }
    if (state.recovery.isNotBlank()) {
        var confirmed by remember { mutableStateOf(false) }
        AlertDialog(onDismissRequest = {}, title = { Text("Guarda tu clave de recuperación local") },
            text = { Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("Esta clave pertenece solo a esta bóveda local. Sin contraseña ni clave no podrás recuperar sus archivos.")
                androidx.compose.foundation.text.selection.SelectionContainer { Text(state.recovery, fontWeight = FontWeight.Bold) }
                Row(verticalAlignment = Alignment.CenterVertically) { Checkbox(checked = confirmed, onCheckedChange = { confirmed = it }); Text("Ya la guardé en un lugar seguro") }
            } }, confirmButton = { Button(onClick = model::confirmRecovery, enabled = confirmed) { Text("Continuar") } })
    }
    if (showDialog) {
        AlertDialog(onDismissRequest = { showDialog = false; password = ""; repeatPassword = ""; recovery = "" },
            title = { Text(if (recovering) "Recuperar bóveda local" else if (creating) "Crear bóveda local" else "Abrir bóveda local") },
            text = { Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(selectedPath, style = MaterialTheme.typography.bodySmall)
                if (creating) OutlinedTextField(value = newName, onValueChange = { newName = it }, label = { Text("Nombre de la carpeta nueva") }, singleLine = true)
                if (recovering) LocalPassword(recovery, { recovery = it }, "Clave de recuperación de esta bóveda")
                LocalPassword(password, { password = it }, if (creating || recovering) "Contraseña nueva de la bóveda local (mínimo 12)" else "Contraseña actual de esta bóveda local")
                if (creating || recovering) LocalPassword(repeatPassword, { repeatPassword = it }, "Repite la contraseña nueva")
                if (!creating && !recovering) {
                    Text("Es la contraseña con la que se creó esta bóveda, no la de WebDAV.", style = MaterialTheme.typography.bodySmall)
                    if (VaultBiometrics.has(activity, VaultBiometrics.localScope(selectedPath))) {
                        OutlinedButton(onClick = { showDialog = false; password = ""; model.openWithFingerprint(activity, selectedPath) }) { Text("Abrir con biometría") }
                    }
                    TextButton(onClick = { recovering = true; password = "" }) { Text("Olvidé la contraseña") }
                }
            } },
            confirmButton = { Button(enabled = password.isNotEmpty() && (!(creating || recovering) || (password.length >= 12 && password == repeatPassword)), onClick = {
                val name = newName.trim()
                if (creating && (name.isBlank() || name == "." || name == ".." || name.contains('/') || name.contains('\\'))) {
                    model.reportError("Usa un nombre de carpeta válido.")
                } else {
                    val path = if (creating) File(selectedPath, name).path else selectedPath
                    model.open(path, password, creating, if (recovering) recovery else "")
                    showDialog = false; password = ""; repeatPassword = ""; recovery = ""
                }
            }) { Text(if (creating) "Crear" else if (recovering) "Recuperar" else "Abrir") } },
            dismissButton = { TextButton(onClick = { showDialog = false; password = ""; repeatPassword = ""; recovery = "" }) { Text("Cancelar") } })
    }
    exporting?.let { item ->
        AlertDialog(onDismissRequest = { exporting = null }, title = { Text("Exportar copia descifrada") },
            text = { Column {
                Text("${item.name}: la copia exportada quedará sin cifrar fuera de la bóveda.")
                OutlinedTextField(value = exportPath, onValueChange = { exportPath = it }, label = { Text("Carpeta de destino existente") })
                OutlinedButton(onClick = { exportItem = item; exporting = null; exportPicker.launch(null) }) { Text("Seleccionar destino") }
            } }, confirmButton = { Button(onClick = {
                runCatching { val folder = File(exportPath.trim()); if (!folder.isDirectory) require(folder.mkdirs()) { "No se pudo crear el destino." }; model.export(item, folder.path) }
                    .onFailure { model.reportError(it.message ?: "Destino no accesible.") }
                exporting = null
            }) { Text("Exportar a esta ruta") } }, dismissButton = { TextButton(onClick = { exporting = null }) { Text("Cancelar") } })
    }
    if (showNewFolderDialog) {
        AlertDialog(
            onDismissRequest = { showNewFolderDialog = false; newFolderName = "" },
            title = { Text("Nueva carpeta") },
            text = {
                OutlinedTextField(
                    value = newFolderName,
                    onValueChange = { newFolderName = it },
                    label = { Text("Nombre de la carpeta") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            },
            confirmButton = {
                Button(enabled = newFolderName.isNotBlank(), onClick = {
                    val n = newFolderName.trim()
                    showNewFolderDialog = false
                    newFolderName = ""
                    model.createFolder(n)
                }) { Text("Crear") }
            },
            dismissButton = { TextButton(onClick = { showNewFolderDialog = false; newFolderName = "" }) { Text("Cancelar") } },
        )
    }
    renamingItem?.let { item ->
        AlertDialog(
            onDismissRequest = { renamingItem = null; renameText = "" },
            title = { Text("Renombrar") },
            text = {
                OutlinedTextField(
                    value = renameText,
                    onValueChange = { renameText = it },
                    label = { Text("Nuevo nombre") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            },
            confirmButton = {
                Button(enabled = renameText.isNotBlank(), onClick = {
                    val n = renameText.trim()
                    renamingItem = null
                    renameText = ""
                    model.renameItem(item, n)
                }) { Text("Renombrar") }
            },
            dismissButton = { TextButton(onClick = { renamingItem = null; renameText = "" }) { Text("Cancelar") } },
        )
    }
    movingItem?.let { item ->
        val filteredDirs = moveDirs.filter { !(item.directory && it.first == item.id) }
        AlertDialog(
            onDismissRequest = { movingItem = null },
            title = { Text("Mover «${item.name}»") },
            text = {
                LazyColumn(modifier = Modifier.heightIn(max = 320.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    items(filteredDirs, key = { it.first }) { (dirId, dirPath) ->
                        OutlinedButton(
                            onClick = {
                                movingItem = null
                                model.moveItem(item, dirId)
                            },
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text(dirPath, modifier = Modifier.fillMaxWidth()) }
                    }
                }
            },
            confirmButton = {},
            dismissButton = { TextButton(onClick = { movingItem = null }) { Text("Cancelar") } },
        )
    }
    deletingItem?.let { item ->
        AlertDialog(
            onDismissRequest = { deletingItem = null },
            title = { Text("Borrar de la bóveda local") },
            text = { Text("Se eliminará «${item.name}» de la bóveda local (y su contenido si es carpeta). Esta acción no se puede deshacer.") },
            confirmButton = {
                TextButton(onClick = {
                    deletingItem = null
                    model.deleteItem(item)
                }) { Text("Borrar", color = MaterialTheme.colorScheme.error) }
            },
            dismissButton = { TextButton(onClick = { deletingItem = null }) { Text("Cancelar") } },
        )
    }
    state.duplicatePrompt?.let { prompt ->
        val hasWork = prompt.newFiles > 0 || prompt.deleteSource
        AlertDialog(
            onDismissRequest = model::dismissDuplicatePrompt,
            title = { Text("${prompt.existingNames.size} elemento(s) ya existen") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        buildString {
                            if (prompt.newFiles > 0) {
                                append("Los siguientes elementos ya existen y se omitirán (no se sobrescriben). ")
                                append("Se importarán los ${prompt.newFiles} archivo(s) nuevos restantes.")
                            } else {
                                append("Todos los elementos seleccionados ya existen en la bóveda y serán omitidos.")
                            }
                            if (prompt.deleteSource) {
                                append("\n\nTienes marcada la opción de destruir originales. ¿También deseas destruir los originales de los elementos que ya existen?")
                            }
                        },
                    )
                    prompt.existingNames.take(8).forEach { name ->
                        Text("• $name", style = MaterialTheme.typography.bodySmall)
                    }
                    if (prompt.existingNames.size > 8) {
                        Text("… y ${prompt.existingNames.size - 8} más", style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = {
                if (!hasWork) {
                    Button(onClick = model::dismissDuplicatePrompt) { Text("Entendido") }
                } else if (prompt.deleteSource) {
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        if (prompt.newFiles > 0) {
                            OutlinedButton(onClick = { model.confirmDuplicateImport(false) }) { Text("Sin destruirlos") }
                        }
                        Button(
                            onClick = { model.confirmDuplicateImport(true) },
                            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
                        ) { Text("Destruir existentes") }
                    }
                } else {
                    Button(onClick = { model.confirmDuplicateImport(false) }) { Text("Continuar (omitir)") }
                }
            },
            dismissButton = {
                if (hasWork) {
                    TextButton(onClick = model::dismissDuplicatePrompt) { Text("Cancelar") }
                }
            },
        )
    }
    if (showSendToCloudDialog && cloudViewModel != null) {
        val cloudOpen = !cloudState?.sessionId.isNullOrBlank()
        val hasWebDav = cloudViewModel.hasSavedWebDavConfig()
        AlertDialog(
            onDismissRequest = { showSendToCloudDialog = false },
            title = { Text("Enviar bóveda local a la nube (sin recifrar)") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(
                        "Tus archivos ya están cifrados con AES-256-GCM. Elige cómo enviarlos a WebDAV sin volver a cifrarlos:",
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth().clickable { sendCloudMode = "raw" },
                    ) {
                        RadioButton(selected = sendCloudMode == "raw", onClick = { sendCloudMode = "raw" })
                        Column(Modifier.padding(start = 6.dp)) {
                            Text("Subir tal cual a WebDAV (respaldo directo)", fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.bodyMedium)
                            Text("Sube .mixcoara, index.gcm y d/*.gcm tal cual en una carpeta remota. Conserva su contraseña y omite .gcm ya subidos.", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth().clickable(enabled = cloudOpen) { sendCloudMode = "integrate" },
                    ) {
                        RadioButton(selected = sendCloudMode == "integrate", enabled = cloudOpen, onClick = { sendCloudMode = "integrate" })
                        Column(Modifier.padding(start = 6.dp)) {
                            Text("Integrar en la bóveda WebDAV abierta", fontWeight = FontWeight.SemiBold, style = MaterialTheme.typography.bodyMedium)
                            Text(
                                if (cloudOpen) "Integra los archivos ya cifrados dentro de tu bóveda WebDAV para verlos y descargarlos desde la pestaña «Bóveda»."
                                else "Abre primero tu bóveda WebDAV en la pestaña «Bóveda» para usar esta opción.",
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                    }
                    OutlinedTextField(
                        value = sendCloudFolderName,
                        onValueChange = { sendCloudFolderName = it },
                        label = { Text("Nombre de carpeta en la nube") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (!hasWebDav && sendCloudMode == "raw") {
                        Text(
                            "Configura primero tus credenciales WebDAV en la pestaña «Bóveda».",
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
            },
            confirmButton = {
                Button(
                    enabled = (sendCloudMode == "raw" && hasWebDav) || (sendCloudMode == "integrate" && cloudOpen),
                    onClick = {
                        val destName = sendCloudFolderName.trim().ifBlank { File(state.path).name.ifBlank { "BovedaLocal" } }
                        showSendToCloudDialog = false
                        if (sendCloudMode == "raw") {
                            cloudViewModel.uploadLocalVaultRaw(state.path, destName)
                        } else {
                            cloudViewModel.integrateLocalVault(state.session, destName)
                        }
                    },
                ) { Text("Enviar a la nube") }
            },
            dismissButton = { TextButton(onClick = { showSendToCloudDialog = false }) { Text("Cancelar") } },
        )
    }
    if (state.error.isNotBlank() || state.message.isNotBlank()) {
        AlertDialog(onDismissRequest = model::dismissMessage, title = { Text(if (state.error.isNotBlank()) "No se completó la operación" else "Mixcoara Local") },
            text = { Text(state.error.ifBlank { state.message }) }, confirmButton = { TextButton(onClick = model::dismissMessage) { Text("Entendido") } })
    }
    if (state.busy) {
        AlertDialog(onDismissRequest = {}, title = { Text(state.phase.ifBlank { "Procesando bóveda local" }) }, text = { Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
            if (state.stage.isNotBlank()) {
                Text(state.stage, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
            }
            if (state.current.isNotBlank()) {
                Text(state.current)
            }
            if (state.total > 0) {
                val fraction = (state.done.toDouble() / state.total).toFloat().coerceIn(0f, 1f)
                LinearProgressIndicator(progress = { fraction }, modifier = Modifier.fillMaxWidth())
                val filesInfo = if (state.filesTotal > 0) " · ${state.files}/${state.filesTotal} archivos" else ""
                Text("${(fraction * 100).toInt()}% · ${formatBytes(state.done)} de ${formatBytes(state.total)}$filesInfo")
            } else {
                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
                if (state.filesTotal > 0) {
                    Text("Archivos mapeados: ${state.filesTotal}", style = MaterialTheme.typography.bodySmall)
                }
            }
            Text("Los archivos originales no se borran.")
        } }, confirmButton = { TextButton(onClick = model::cancel) { Text("Cancelar operación de archivos") } })
    }
    if (legacy && legacyContent != null) {
        // Mientras se muestra la compatibilidad .mixcoara, el atrás devuelve a la lista.
        BackHandler(enabled = true) { legacy = false }
        Column(Modifier.fillMaxSize()) {
            TextButton(onClick = { legacy = false }) { Text("Volver a bóvedas locales independientes") }
            Box(Modifier.weight(1f)) { legacyContent() }
        }
        return
    }
    LazyColumn(modifier = Modifier.fillMaxSize().safeDrawingPadding(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            if (onExit != null) TextButton(onClick = { model.lock(onExit) }, enabled = !state.busy) { Text("Volver al inicio") }
            Card {
                Row(Modifier.fillMaxWidth().padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                    Image(painterResource(R.drawable.mixcoara_icon), "Ícono oficial de Mixcoara", Modifier.size(54.dp))
                    Column(Modifier.weight(1f).padding(start = 12.dp)) {
                        Text("Bóvedas locales", style = MaterialTheme.typography.titleLarge, fontWeight = FontWeight.Bold)
                        Text("Directorios cifrados con contraseña propia. Sin nube ni WebDAV.", style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        }
        if (state.session.isBlank()) {
            item {
                Button(onClick = { creating = true; recovering = false; vaultPicker.launch(null) }, modifier = Modifier.fillMaxWidth()) { Text("Crear bóveda local nueva") }
                OutlinedButton(onClick = { creating = false; recovering = false; vaultPicker.launch(null) }, modifier = Modifier.fillMaxWidth()) { Text("Añadir / abrir bóveda local existente") }
                Text("El selector admite carpetas del almacenamiento interno principal. También puedes indicar una ruta local accesible.", style = MaterialTheme.typography.bodySmall)
            }
            item {
                TextButton(onClick = { showManualLocation = !showManualLocation }) {
                    Text(if (showManualLocation) "Ocultar entrada manual" else "Usar ruta local manual")
                }
                if (showManualLocation) {
                    OutlinedTextField(value = manualPath, onValueChange = { manualPath = it }, label = { Text("Ruta local de carpeta") }, modifier = Modifier.fillMaxWidth())
                    Row {
                        TextButton(enabled = manualPath.isNotBlank(), onClick = { selectedPath = manualPath.trim(); creating = true; recovering = false; showDialog = true }) { Text("Crear dentro") }
                        TextButton(enabled = manualPath.isNotBlank(), onClick = { selectedPath = manualPath.trim(); creating = false; recovering = false; showDialog = true }) { Text("Abrir esta bóveda") }
                    }
                }
            }
            items(model.recentPaths(), key = { it }) { path ->
                Card(Modifier.fillMaxWidth().clickable { selectedPath = path; creating = false; recovering = false; showDialog = true }) {
                    Text(path, Modifier.padding(16.dp))
                }
            }
        } else {
            item {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                    Text("Bóveda local activa", modifier = Modifier.weight(1f), fontWeight = FontWeight.Bold)
                    IconButton(onClick = { contentVisible = !contentVisible }, enabled = !state.busy) {
                        Icon(if (contentVisible) Icons.Rounded.VisibilityOff else Icons.Rounded.Visibility,
                            contentDescription = if (contentVisible) "Ocultar archivos cifrados" else "Mostrar archivos cifrados")
                    }
                    TextButton(onClick = { model.lock() }, enabled = !state.busy) { Text("Bloquear") }
                }
                if (contentVisible) {
                    Text(state.path, style = MaterialTheme.typography.bodySmall)
                    Text("Raíz" + state.crumbs.joinToString("") { " / ${it.second}" })
                } else {
                    Text("Contenido oculto. Toca el ojo para ver archivos y carpetas.", style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (state.crumbs.isNotEmpty()) TextButton(onClick = { model.up(); contentVisible = false }, enabled = !state.busy) { Text("Subir nivel") }
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button(onClick = { importKind = "file" }, enabled = !state.busy, modifier = Modifier.weight(1f)) {
                        Icon(Icons.Rounded.UploadFile, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("Archivo")
                    }
                    OutlinedButton(onClick = { importKind = "folder" }, enabled = !state.busy, modifier = Modifier.weight(1f)) {
                        Icon(Icons.Rounded.DriveFolderUpload, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("Carpeta")
                    }
                }
                Spacer(Modifier.height(6.dp))
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(
                        onClick = { newFolderName = ""; showNewFolderDialog = true },
                        enabled = !state.busy,
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(Icons.Rounded.CreateNewFolder, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("Nueva carpeta")
                    }
                    if (cloudViewModel != null) {
                        FilledTonalButton(
                            onClick = {
                                sendCloudMode = "raw"
                                sendCloudFolderName = File(state.path).name.ifBlank { "BovedaLocal" }
                                showSendToCloudDialog = true
                            },
                            enabled = !state.busy && cloudState?.activeProgress == null,
                            modifier = Modifier.weight(1f),
                        ) {
                            Icon(Icons.Rounded.CloudUpload, contentDescription = null, modifier = Modifier.size(18.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("Enviar a nube")
                        }
                    }
                }
                if (contentVisible) {
                    Spacer(Modifier.height(8.dp))
                    OutlinedTextField(
                        value = state.searchQuery,
                        onValueChange = { model.search(it) },
                        placeholder = { Text("Buscar archivos o carpetas…") },
                        leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                        trailingIcon = {
                            if (state.searchQuery.isNotEmpty()) {
                                IconButton(onClick = { model.search("") }) {
                                    Icon(Icons.Rounded.Clear, contentDescription = "Limpiar búsqueda")
                                }
                            }
                        },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                val isSearching = state.searchQuery.trim().isNotEmpty()
                val shownEntries = if (isSearching) state.searchResults else state.entries
                if (contentVisible && shownEntries.isEmpty()) {
                    Text(if (isSearching) "Sin coincidencias para tu búsqueda." else "Esta carpeta de la bóveda está vacía.")
                }
            }
            if (contentVisible) {
                val isSearching = state.searchQuery.trim().isNotEmpty()
                val shownEntries = if (isSearching) state.searchResults else state.entries
                items(shownEntries, key = { it.id }) { item ->
                    Card(Modifier.fillMaxWidth()) {
                        Column(Modifier.padding(14.dp)) {
                            Text(item.name, fontWeight = FontWeight.Bold)
                            val meta = formatFileMeta(item.size, item.mtime, item.directory)
                            val sub = if (isSearching && item.relPath.isNotBlank()) "$meta · ${item.relPath}" else meta
                            Text(sub, style = MaterialTheme.typography.bodySmall)
                            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                                if (item.directory) TextButton(onClick = { model.search(""); model.navigate(item); contentVisible = false }, enabled = !state.busy) { Text("Abrir") }
                                TextButton(onClick = { exporting = item }, enabled = !state.busy) { Text("Exportar") }
                                TextButton(onClick = {
                                    model.loadDirsForMove { dirs ->
                                        moveDirs = dirs
                                        movingItem = item
                                    }
                                }, enabled = !state.busy) { Text("Mover") }
                                TextButton(onClick = { renameText = item.name; renamingItem = item }, enabled = !state.busy) { Text("Renombrar") }
                                TextButton(onClick = { deletingItem = item }, enabled = !state.busy) {
                                    Text("Borrar", color = MaterialTheme.colorScheme.error)
                                }
                            }
                        }
                    }
                }
            }
        }
        if (legacyContent != null && !state.busy && state.session.isBlank()) item {
            TextButton(onClick = { legacy = true }) { Text("Compatibilidad: archivos .mixcoara anteriores") }
        }
    }
}
