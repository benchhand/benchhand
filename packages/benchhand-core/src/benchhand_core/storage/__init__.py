# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The storage helpers v8 keeps (design-v8.7 §13 storage/; M5.7 slice (f)): atomic writes and durable folders
(`atomic`), contained, bounded reads of regular files (`inside`), the files a call read (`observed`) and reads
through a caller's opener (`served`), the project and store locks (`lock`), and the user state and cache folders
(`user_folders`). The prototype's zones, sealed bundles, object store and state database went with the record
store; the v8 project store is `benchhand_core.project`."""
