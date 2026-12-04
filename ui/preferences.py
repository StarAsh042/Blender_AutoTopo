"""AutoTopology addon preferences.

Engines always use the binaries bundled under ``bin/<engine>/``.
No manual executable paths are exposed; this class exists only as the
addon's AddonPreferences registration point.
"""

import bpy
from bpy.types import AddonPreferences

from .i18n import t


class AUTOTOPO_Preferences(AddonPreferences):
    bl_idname = "Blender_AutoTopology"

    def draw(self, context):
        layout = self.layout
        layout.label(
            text=t("Engines use the bundled binaries under bin/<engine>/."),
            icon='INFO',
        )