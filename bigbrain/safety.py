# bigbrain/safety.py

from dataclasses import dataclass


DANGEROUS_COMMANDS = [
    "rm",
    "del",
    "erase",
    "rmdir",
    "rd",
    "remove-item",
    "ri",
    "format",
    "diskpart",
    "clean",
    "convert",
    "bcdedit",
    "bootrec",
    "bootsect",
    "chkdsk",
    "shutdown",
    "restart-computer",
    "stop-computer",
    "logoff",
    "taskkill",
    "kill",
    "stop-process",
    "spps",
    "net user",
    "net localgroup",
    "add-localuser",
    "remove-localuser",
    "disable-localuser",
    "enable-localuser",
    "set-localuser",
    "new-localuser",
    "add-localgroupmember",
    "remove-localgroupmember",
    "takeown",
    "icacls",
    "cacls",
    "attrib",
    "reg delete",
    "reg add",
    "reg import",
    "regedit",
    "netsh",
    "set-netfirewallprofile",
    "new-netfirewallrule",
    "remove-netfirewallrule",
    "disable-netadapter",
    "enable-netadapter",
    "ipconfig /release",
    "sc delete",
    "sc stop",
    "stop-service",
    "set-service",
    "new-service",
    "delete-service",
    "winget uninstall",
    "choco uninstall",
    "scoop uninstall",
    "npm uninstall -g",
    "pip uninstall",
    "invoke-expression",
    "iex",
    "invoke-webrequest",
    "iwr",
    "curl",
    "wget",
    "start-bitstransfer",
    "set-executionpolicy",
    "setx path",
    "mountvol",
    "subst",
]

NESTED_SHELL_COMMANDS = {
    ".",
    "bash",
    "bash.exe",
    "bun",
    "bun.exe",
    "cscript",
    "cscript.exe",
    "deno",
    "deno.exe",
    "dotnet",
    "dotnet.exe",
    "java",
    "java.exe",
    "msbuild",
    "msbuild.exe",
    "node",
    "node.exe",
    "npm",
    "npm.cmd",
    "npx",
    "npx.cmd",
    "perl",
    "perl.exe",
    "php",
    "php.exe",
    "pip",
    "pip.exe",
    "pip3",
    "pip3.exe",
    "pnpm",
    "pnpm.cmd",
    "py",
    "py.exe",
    "python",
    "python.exe",
    "python3",
    "python3.exe",
    "ruby",
    "ruby.exe",
    "sh",
    "sh.exe",
    "wsl",
    "wsl.exe",
    "yarn",
    "yarn.cmd",
    "cmd",
    "cmd.exe",
    "powershell",
    "powershell.exe",
    "pwsh",
    "pwsh.exe",
    "start-process",
    "start",
    "saps",
    "invoke-command",
    "icm",
    "wscript",
    "wscript.exe",
    "mshta",
    "mshta.exe",
}

DANGEROUS_PARAMETERS = {
    "-recurse",
    "-force",
    "-r",
    "-rf",
    "/s",
    "/q",
    "/f",
}

PROTECTED_PATHS = (
    "c:\\windows",
    "c:\\program files",
    "c:\\program files (x86)",
    "c:\\users",
    "$env:userprofile",
    "$home",
)

UNQUOTED_CONTROL_CHARACTERS = frozenset("&|;><(){}[]#")


@dataclass(frozen=True)
class _Token:
    value: str
    had_quoted_text: bool
    had_unquoted_text: bool


class _UnsafeSyntax(ValueError):
    pass


def _tokenize_powershell(command: str):
    tokens = []
    current = []
    quote = None
    had_quoted_text = False
    had_unquoted_text = False

    def finish_token():
        nonlocal current, had_quoted_text, had_unquoted_text

        if current or had_quoted_text:
            tokens.append(_Token(
                value="".join(current),
                had_quoted_text=had_quoted_text,
                had_unquoted_text=had_unquoted_text,
            ))

        current = []
        had_quoted_text = False
        had_unquoted_text = False

    for character in command:
        if character == "\x00" or character in "\r\n\x0b\x0c\x85\u2028\u2029":
            raise _UnsafeSyntax("Commands must contain exactly one line.")

        if quote == "'":
            if character == "'":
                quote = None
            else:
                current.append(character)
                had_quoted_text = True
            continue

        if quote == '"':
            if character == '"':
                quote = None
            elif character == "`":
                raise _UnsafeSyntax("PowerShell escape syntax is not allowed.")
            else:
                current.append(character)
                had_quoted_text = True
            continue

        if character in {"'", '"'}:
            quote = character
            had_quoted_text = True
            continue

        if character == "`":
            raise _UnsafeSyntax("PowerShell escape syntax is not allowed.")

        if character in UNQUOTED_CONTROL_CHARACTERS:
            raise _UnsafeSyntax("PowerShell chaining and expression syntax is not allowed.")

        if character.isspace():
            finish_token()
            continue

        current.append(character)
        had_unquoted_text = True

    if quote is not None:
        raise _UnsafeSyntax("Unterminated quoted string.")

    finish_token()
    return tokens


def _normalized_command_name(token: str):
    normalized = token.strip().lower().replace("/", "\\")
    basename = normalized.rsplit("\\", 1)[-1]

    if basename.endswith(".exe"):
        basename = basename[:-4]

    return basename


def _matches_dangerous_command(tokens):
    normalized_tokens = [token.value.strip().lower() for token in tokens]
    normalized_tokens[0] = _normalized_command_name(tokens[0].value)

    for command in DANGEROUS_COMMANDS:
        command_parts = command.split()

        if normalized_tokens[:len(command_parts)] == command_parts:
            return True

    return False


def _is_protected_path(value: str):
    normalized = value.strip().lower().replace("/", "\\")

    for protected_path in PROTECTED_PATHS:
        if normalized == protected_path or normalized.startswith(protected_path + "\\"):
            return True

    return "system32" in normalized.split("\\")


def is_safe_command(command: str) -> bool:
    if not isinstance(command, str) or not command.strip():
        return False

    try:
        tokens = _tokenize_powershell(command.strip())
    except _UnsafeSyntax:
        return False

    if not tokens:
        return False

    first_token = tokens[0]

    if (
        not first_token.had_unquoted_text
        or first_token.had_quoted_text
        or first_token.value.strip().lower() == "needs_confirmation"
    ):
        return False

    command_name = _normalized_command_name(first_token.value)

    if command_name in NESTED_SHELL_COMMANDS or _matches_dangerous_command(tokens):
        return False

    for token in tokens[1:]:
        value = token.value.strip()
        lowered = value.lower()

        if token.had_quoted_text and token.had_unquoted_text:
            return False

        if lowered in DANGEROUS_PARAMETERS:
            return False

        if lowered.startswith(("-recurse:", "-force:")):
            return False

        if "*" in value or "?" in value:
            return False

        if _is_protected_path(value):
            return False

    return True
