import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import mixcoara_bridge


class InboxBridgeTests(unittest.TestCase):
    def test_cloud_folder_uses_folder_import_and_accepts_empty_folder(self):
        session_id = "inbox-cloud-folder-test"
        previous = mixcoara_bridge._sesiones.get(session_id)
        mixcoara_bridge._sesiones[session_id] = {
            "dav": object(),
            "llaves": SimpleNamespace(root_uuid="root-id"),
        }
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                folder = Path(temp_dir) / "Carpeta vacía"
                folder.mkdir()
                with (
                    patch.object(
                        mixcoara_bridge,
                        "subir_carpeta",
                        return_value=json.dumps({"ok": True}),
                    ) as subir_carpeta,
                    patch.object(
                        mixcoara_bridge,
                        "obtener_progreso",
                        return_value=json.dumps(
                            {
                                "ok": True,
                                "data": {
                                    "terminado": True,
                                    "resultado": {
                                        "ok": 0,
                                        "carpetas": 1,
                                        "fallidos": [],
                                        "omitidos": [],
                                    },
                                },
                            }
                        ),
                    ),
                ):
                    self.assertTrue(
                        mixcoara_bridge._importar_elemento_entrada(
                            "cloud", session_id, folder
                        )
                    )
                    subir_carpeta.assert_called_once()
                    self.assertEqual(subir_carpeta.call_args.args[1], str(folder))
        finally:
            if previous is None:
                mixcoara_bridge._sesiones.pop(session_id, None)
            else:
                mixcoara_bridge._sesiones[session_id] = previous


if __name__ == "__main__":
    unittest.main()
