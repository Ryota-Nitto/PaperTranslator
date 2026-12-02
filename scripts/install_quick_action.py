#!/usr/bin/env python3
"""Install the Paper Translator macOS Quick Action."""

from __future__ import annotations

import os
import plistlib
import shlex
import subprocess
import tempfile
from pathlib import Path


REPO_DIR = Path(__file__).resolve().parents[1]
ACTION_SCRIPT = REPO_DIR / "scripts" / "paper-translator-quick-action.sh"
PROGRESS_SOURCE = REPO_DIR / "scripts" / "progress_menubar.swift"
PROGRESS_APP = REPO_DIR / "scripts" / "paper-translator-progress-menubar"
SERVICES_DIR = Path.home() / "Library" / "Services"
WORKFLOW_DIR = SERVICES_DIR / "Paper Translator.workflow"
CONTENTS_DIR = WORKFLOW_DIR / "Contents"
DOCUMENT_WFLOW = CONTENTS_DIR / "document.wflow"
INFO_PLIST = CONTENTS_DIR / "Info.plist"


COMMAND = f'/bin/zsh {shlex.quote(str(ACTION_SCRIPT))} "$@"'


def workflow_document() -> dict:
    return {
        "AMApplicationBuild": "521",
        "AMApplicationVersion": "2.10",
        "AMDocumentVersion": "2",
        "actions": [
            {
                "action": {
                    "AMAccepts": {
                        "Container": "List",
                        "Optional": True,
                        "Types": ["com.apple.cocoa.path"],
                    },
                    "AMActionVersion": "2.0.3",
                    "AMApplication": ["Automator"],
                    "AMParameterProperties": {
                        "COMMAND_STRING": {},
                        "CheckedForUserDefaultShell": {},
                        "inputMethod": {},
                        "shell": {},
                    },
                    "AMProvides": {
                        "Container": "List",
                        "Types": ["com.apple.cocoa.path"],
                    },
                    "ActionBundlePath": "/System/Library/Automator/Run Shell Script.action",
                    "ActionName": "Run Shell Script",
                    "ActionParameters": {
                        "COMMAND_STRING": COMMAND,
                        "CheckedForUserDefaultShell": True,
                        "inputMethod": 1,
                        "shell": "/bin/zsh",
                    },
                    "BundleIdentifier": "com.apple.RunShellScript",
                    "CFBundleVersion": "2.0.3",
                    "CanShowSelectedItemsWhenRun": False,
                    "CanShowWhenRun": True,
                    "Category": ["AMCategoryUtilities"],
                    "Class Name": "RunShellScriptAction",
                    "InputUUID": "F04B6F78-5EB7-46CC-8904-865C4F472F16",
                    "Keywords": ["Shell", "Script", "Command", "Run", "Unix"],
                    "OutputUUID": "C15E089D-B7E8-4E83-96B0-E0D7366D5A92",
                    "UUID": "2B1B4967-839C-4639-8AC1-41C2CF8D22B2",
                    "UnlocalizedApplications": ["Automator"],
                    "arguments": {
                        "0": {
                            "default value": "",
                            "name": "COMMAND_STRING",
                            "required": "0",
                            "type": "0",
                            "uuid": "0",
                        },
                        "1": {
                            "default value": "0",
                            "name": "CheckedForUserDefaultShell",
                            "required": "0",
                            "type": "0",
                            "uuid": "1",
                        },
                        "2": {
                            "default value": "0",
                            "name": "inputMethod",
                            "required": "0",
                            "type": "0",
                            "uuid": "2",
                        },
                        "3": {
                            "default value": "/bin/zsh",
                            "name": "shell",
                            "required": "0",
                            "type": "0",
                            "uuid": "3",
                        },
                    },
                    "isViewVisible": True,
                    "location": "309.000000:276.000000",
                    "nibPath": "/System/Library/Automator/Run Shell Script.action/Contents/Resources/English.lproj/main.nib",
                },
                "isViewVisible": True,
            }
        ],
        "connectors": {},
        "workflowMetaData": {
            "applicationBundleIDsByPath": {},
            "applicationPaths": [],
            "inputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "outputTypeIdentifier": "com.apple.Automator.nothing",
            "presentationMode": 15,
            "processesInput": True,
            "serviceApplicationBundleIdentifier": "com.apple.finder",
            "serviceApplicationPath": "/System/Library/CoreServices/Finder.app",
            "serviceInputTypeIdentifier": "com.apple.Automator.fileSystemObject",
            "serviceInputTypeIdentifierVersion": 1,
            "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
            "serviceProcessesInput": True,
            "systemImageName": "doc.text.magnifyingglass",
            "useAutomaticInputType": False,
            "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
        },
    }


def info_plist() -> dict:
    return {
        "CFBundleDevelopmentRegion": "English",
        "CFBundleIdentifier": "local.paper-translator.quick-action",
        "CFBundleName": "Paper Translator",
        "CFBundlePackageType": "BNDL",
        "CFBundleShortVersionString": "1.1",
        "CFBundleVersion": "2",
        "NSServices": [
            {
                "NSMenuItem": {"default": "Paper Translator"},
                "NSMessage": "runWorkflowAsService",
                "NSRequiredContext": {"NSApplicationIdentifier": "com.apple.finder"},
                "NSReturnTypes": [],
                "NSSendFileTypes": ["com.adobe.pdf", "com.apple.pdf"],
            }
        ],
    }


def main() -> int:
    if not ACTION_SCRIPT.exists():
        raise SystemExit(f"Missing action script: {ACTION_SCRIPT}")

    os.chmod(ACTION_SCRIPT, 0o755)
    if PROGRESS_SOURCE.exists() and (
        not PROGRESS_APP.exists()
        or PROGRESS_SOURCE.stat().st_mtime > PROGRESS_APP.stat().st_mtime
    ):
        subprocess.run(
            [
                "/usr/bin/swiftc",
                str(PROGRESS_SOURCE),
                "-o",
                str(PROGRESS_APP),
                "-framework",
                "AppKit",
            ],
            check=True,
        )
        os.chmod(PROGRESS_APP, 0o755)

    CONTENTS_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CONTENTS_DIR) as stage:
        for destination, data in [
            (DOCUMENT_WFLOW, workflow_document()),
            (INFO_PLIST, info_plist()),
        ]:
            staged = Path(stage) / destination.name
            staged.write_bytes(plistlib.dumps(data, sort_keys=False))
            staged.replace(destination)

    print(f"Installed: {WORKFLOW_DIR}")
    print("Use Finder: select PDF -> right click -> Quick Actions -> Paper Translator")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
