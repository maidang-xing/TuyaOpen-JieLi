"""Per-chip vendor build inputs the audio adapter needs.

JieLi's per-app Makefiles list their sources explicitly, so enabling the audio
adapter means naming the vendor runtime it calls. Keep that knowledge as data
so adding a chip or a feature is a table edit, not new control flow.
"""

from __future__ import annotations


class AudioProfile:
    def __init__(self, vendor_sources, includes, per_file_flags, link_libs,
                 staged_vendor_trees=(), staged_vendor_files=(),
                 defines=()):
        self.vendor_sources = tuple(vendor_sources)
        self.includes = tuple(includes)
        self.per_file_flags = tuple(per_file_flags)
        self.link_libs = tuple(link_libs)
        # -D flags the staged vendor build needs. The vendor gates its
        # sdk_used_list.c symbol list - and therefore which archive members the
        # LTO plugin pulls in - on these macros.
        self.defines = tuple(defines)
        # Vendor SDK-root directories linked read-only into the staged root
        # because the minimal staging does not copy them, plus the files that
        # must exist in the vendor checkout for those links to be usable.
        self.staged_vendor_trees = tuple(staged_vendor_trees)
        self.staged_vendor_files = tuple(staged_vendor_files)


# The staged board's own sdk_config.h / jlstream_node_cfg.h / app_config.h are
# not self-contained, so every object that pulls in a vendor media header needs
# them force-included. Applied per object rather than globally so the rest of
# the tree keeps its own configuration.
_WL83_MEDIA_CFLAGS = (
    "-include ../../../../../apps/wifi_camera/board/wl83/sdk_config.h "
    "-include ../../../../../apps/wifi_camera/board/wl83/jlstream_node_cfg.h "
    "-DBOARD_CONFIG_H "
    "-include ../../../../../apps/wifi_camera/include/app_config.h "
    "-include ../../../../../audio/cpu/wl83/audio_config_def.h"
)

# Objects compiled from the vendor audio runtime, in the order the vendor's own
# Makefiles list them. Kept explicit because the vendor ships no dependency
# manifest for "what does the audio runtime need".
_WL83_AUDIO_OBJECTS = (
    "objs/audio/log_config/lib_media_config.c.o",
    "objs/audio/common/audio_general.c.o",
    "objs/audio/CVP/audio_cvp.c.o",
    "objs/audio/common/audio_dvol.c.o",
    "objs/audio/cpu/wl83/audio_setup.c.o",
    "objs/audio/common/audio_node_config.c.o",
    "objs/audio/common/audio_volume_mixer.c.o",
    "objs/audio/common/common_func.c.o",
    "objs/audio/cpu/wl83/audio_config.c.o",
    "objs/audio/framework/plugs/source/adc_file.c.o",
    "objs/audio/framework/plugs/source/multi_ch_adc_file.c.o",
    "objs/audio/framework/nodes/volume_node.c.o",
    "objs/audio/interface/player/a2dp_player.c.o",
    "objs/audio/interface/player/esco_player.c.o",
)

# Per-chip audio platform data for the staged board.c, transcribed from the
# vendor board profiles. JIELI_AUDIO_* macros come from the TuyaOpen board's
# audio_config.h, staged next to board.c as tuya_board_audio_config.h.
AUDIO_PROFILES = {
    "wl82": AudioProfile(
        vendor_sources=("apps/common/audio_music/audio_config.c",),
        includes=("include_lib/media",),
        per_file_flags=(),
        # audio_server.a holds pcm_decoder.c.o, but the LTO plugin only pulls an
        # archive member that sdk_used_list.c references, and that file gates
        # every decoder on a CONFIG_*_DEC_ENABLE macro. The staged app inherits
        # demo_hello's app_config.h, which defines none of them, so
        # .audio_decoder came out empty and AUDIO_DEC_OPEN failed with -14.
        # Verified by reading the linked ELF: audio_decoder_begin == end before
        # this, and the single entry's name is "pcm" after.
        #
        # Only the decoder switches belong here. CONFIG_AUDIO_ENABLE and
        # CONFIG_AUDIO_ONCHIP are already written globally by
        # sdk_overlay.create_staging_tree, so listing them would be dead data.
        defines=(
            "CONFIG_PCM_DEC_ENABLE",
            "CONFIG_PCM_ENC_ENABLE",
        ),
        link_libs=("audio_server.a", "media_app.a"),
    ),
    "wl83": AudioProfile(
        vendor_sources=(
            "audio/log_config/lib_media_config.c",
            "audio/CVP/audio_cvp.c",
            "audio/common/audio_dvol.c",
            "audio/common/audio_general.c",
            "audio/common/audio_node_config.c",
            "audio/common/audio_volume_mixer.c",
            "audio/common/common_func.c",
            "audio/cpu/wl83/audio_config.c",
            "audio/cpu/wl83/audio_setup.c",
            "audio/framework/plugs/source/adc_file.c",
            "audio/framework/plugs/source/multi_ch_adc_file.c",
            "audio/framework/nodes/volume_node.c",
            "audio/interface/player/a2dp_player.c",
            "audio/interface/player/esco_player.c",
        ),
        includes=(
            "include_lib/media",
            "include_lib/media/cpu/wl83",
            "include_lib/media/cpu/wl83/asm",
            "include_lib/media/framework/include",
            "include_lib/media/cvp",
            "audio/cpu/wl83",
            "audio/CVP",
            "audio",
            "audio/common",
            "audio/effect",
            "audio/effect/spatial_effect",
            "audio/framework/include",
            "audio/interface",
            "audio/interface/includes",
            "apps/wifi_camera/include",
            "apps/wifi_camera/board/wl83",
        ),
        per_file_flags=tuple((obj, _WL83_MEDIA_CFLAGS) for obj in _WL83_AUDIO_OBJECTS),
        link_libs=("media.a", "stream_media_server.a", "fs.a"),
        staged_vendor_trees=("audio", "apps/wifi_camera"),
        staged_vendor_files=(
            "audio/log_config/lib_media_config.c",
            "apps/wifi_camera/board/wl83/sdk_config.h",
            "apps/wifi_camera/board/wl83/jlstream_node_cfg.h",
        ),
    ),
}
