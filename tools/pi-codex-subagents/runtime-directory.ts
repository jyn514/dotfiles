import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

export function isPrivateRuntimeDirectory(directory: string): boolean {
  try {
    const info = fs.lstatSync(directory);
    return info.isDirectory() && info.uid === os.userInfo().uid && (info.mode & 0o777) === 0o700;
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    if (code === "ENOENT" || code === "ENOTDIR" || code === "EACCES" || code === "ELOOP") return false;
    throw error;
  }
}

function ensurePrivateRuntimeDirectory(directory: string): void {
  try {
    fs.mkdirSync(directory, { mode: 0o700 });
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
  }
  if (!isPrivateRuntimeDirectory(directory)) {
    throw new Error(`Subagent runtime directory must be private and owned by this user: ${directory}`);
  }
}

export function subagentRuntimeDirectory(packageName: string,
  env = process.env, temporaryDirectory = os.tmpdir()) {
  const { uid, username } = os.userInfo();
  const override = env.PI_SUBAGENT_TEMP_DIR;
  const legacyRoot = path.join(override || temporaryDirectory, packageName, username);
  if (override || process.platform === "win32") {
    return { socketDirectory: path.join(legacyRoot, "sockets"), legacyRoot };
  }
  const runtime = env.XDG_RUNTIME_DIR;
  const root = runtime && path.isAbsolute(runtime) && isPrivateRuntimeDirectory(runtime)
    ? path.join(runtime, packageName)
    : path.join(temporaryDirectory, `${packageName}-${uid}`);
  const socketDirectory = path.join(root, "sockets");
  return {
    socketDirectory, legacyRoot,
    ensure: () => {
      ensurePrivateRuntimeDirectory(root);
      ensurePrivateRuntimeDirectory(socketDirectory);
    },
  };
}
