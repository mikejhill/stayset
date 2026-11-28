"""Security hardening settings."""

from __future__ import annotations

from stayset.backends.registry import Hive
from stayset.kinds.registry import RegistryGroup
from stayset.models import Category, Restart, Risk

UAC = RegistryGroup(
    Category.SECURITY,
    Hive.HKLM,
    "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System",
    app="User Account Control",
    tags=("uac",),
)
EXPLORER_POLICY = RegistryGroup(
    Category.SECURITY,
    Hive.HKLM,
    "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\Explorer",
)
CONTROL = RegistryGroup(
    Category.SECURITY,
    Hive.HKLM,
    "SYSTEM\\CurrentControlSet\\Control",
    restart=Restart.REBOOT,
)
DEFENDER = RegistryGroup(
    Category.SECURITY,
    Hive.HKLM,
    "SOFTWARE\\Policies\\Microsoft\\Windows Defender",
    app="Microsoft Defender",
)

SETTINGS = (
    UAC.choice(
        "security.uac_admin_prompt",
        "ConsentPromptBehaviorAdmin",
        "UAC prompt for administrators",
        "What happens when an administrator's app asks for elevation.",
        {
            "no_prompt": 0,
            "credentials_secure_desktop": 1,
            "consent_secure_desktop": 2,
            "credentials": 3,
            "consent": 4,
            "consent_non_windows": 5,
        },
        absent="consent_non_windows",
        recommended="consent_secure_desktop",
        risk=Risk.HIGH,
        details="'no_prompt' lets any program silently gain admin rights.",
    ),
    UAC.boolean(
        "security.uac_secure_desktop",
        "PromptOnSecureDesktop",
        "UAC secure desktop",
        "Dim the screen for UAC prompts so other apps cannot spoof clicks.",
        absent=True,
        recommended=True,
        risk=Risk.MEDIUM,
    ),
    UAC.boolean(
        "security.uac_enabled",
        "EnableLUA",
        "User Account Control",
        "Run apps without admin rights until they ask for elevation.",
        absent=True,
        recommended=True,
        risk=Risk.HIGH,
        restart=Restart.REBOOT,
        details="Turning UAC off also breaks Store apps.",
    ),
    EXPLORER_POLICY.boolean(
        "security.autorun_disabled",
        "NoDriveTypeAutoRun",
        "Disable AutoRun on all drives",
        "Stop media and USB drives running programs when inserted.",
        on=255,
        off=145,
        absent=False,
        recommended=True,
    ),
    CONTROL.boolean(
        "security.remote_desktop",
        "fDenyTSConnections",
        "Remote Desktop",
        "Accept Remote Desktop connections to this machine.",
        on=0,
        off=1,
        subkey="Terminal Server",
        absent=False,
        risk=Risk.MEDIUM,
        restart=Restart.NONE,
        tags=("rdp", "network"),
    ),
    CONTROL.boolean(
        "security.remote_desktop_nla",
        "UserAuthentication",
        "Remote Desktop requires NLA",
        "Require Network Level Authentication before a Remote Desktop session.",
        subkey="Terminal Server\\WinStations\\RDP-Tcp",
        absent=True,
        recommended=True,
        restart=Restart.NONE,
        tags=("rdp", "network"),
    ),
    CONTROL.boolean(
        "security.wdigest_plaintext",
        "UseLogonCredential",
        "WDigest cached credentials",
        "Keep plaintext passwords in memory for WDigest authentication.",
        subkey="SecurityProviders\\WDigest",
        absent=False,
        recommended=False,
        risk=Risk.MEDIUM,
        tags=("credentials",),
    ),
    CONTROL.boolean(
        "security.lsa_protection",
        "RunAsPPL",
        "LSA protection",
        "Run the Local Security Authority as a protected process.",
        subkey="Lsa",
        absent=False,
        recommended=True,
        risk=Risk.MEDIUM,
        tags=("credentials",),
        details="Some old smart-card and VPN drivers fail to load with this on.",
    ),
    RegistryGroup(
        Category.SECURITY,
        Hive.HKLM,
        "SYSTEM\\CurrentControlSet\\Services\\LanmanServer\\Parameters",
        restart=Restart.REBOOT,
    ).boolean(
        "security.smb1_server",
        "SMB1",
        "SMBv1 file sharing server",
        "Serve files over the obsolete SMBv1 protocol.",
        recommended=False,
        risk=Risk.MEDIUM,
        tags=("network",),
    ),
    RegistryGroup(
        Category.SECURITY,
        Hive.HKLM,
        "SOFTWARE\\Policies\\Microsoft\\Windows NT\\DNSClient",
    ).boolean(
        "security.llmnr",
        "EnableMulticast",
        "LLMNR name resolution",
        "Resolve names with multicast LLMNR (spoofable on shared networks).",
        recommended=False,
        tags=("network",),
    ),
    RegistryGroup(
        Category.SECURITY,
        Hive.HKLM,
        "SOFTWARE\\Microsoft\\Windows Script Host\\Settings",
    ).boolean(
        "security.windows_script_host",
        "Enabled",
        "Windows Script Host",
        "Allow .vbs and .js files to run with wscript/cscript.",
        absent=True,
        risk=Risk.MEDIUM,
        details="Some installers and login scripts still need it.",
    ),
    DEFENDER.choice(
        "security.defender_pua",
        "PUAProtection",
        "Block potentially unwanted apps",
        "Defender action for adware, bundleware, and coin miners.",
        {"off": 0, "block": 1, "audit": 2},
        recommended="block",
    ),
)
