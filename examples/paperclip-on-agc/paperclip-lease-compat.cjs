const fs = require('node:fs');
const cp = require('node:child_process');
const file = process.argv[2];
const original = fs.readFileSync(file, 'utf8');
const acquire = 'nativeFileSyncUnsupported: config.backend !== "sandbox-cr",';
const resume = 'nativeFileSyncUnsupported: leaseBackend !== "sandbox-cr",';
if (original.includes('AGC_LEASE_CWD_COMPAT')) {
  console.log('Workspace lease compatibility patch already present.');
  process.exit(0);
}
if (original.split(acquire).length !== 2 || original.split(resume).length !== 2) {
  throw new Error('The pinned Kubernetes plugin does not expose the expected lease metadata paths.');
}
const patched = original.replace(acquire,`// AGC_LEASE_CWD_COMPAT: the sandbox-cr pod template owns /workspace.
      ...(config.backend === "sandbox-cr" ? { remoteCwd: "/workspace" } : {}),
      ${acquire}`)
  .replace(resume,`...(leaseBackend === "sandbox-cr" ? {
        remoteCwd: typeof params.leaseMetadata?.remoteCwd === "string" && params.leaseMetadata.remoteCwd
          ? params.leaseMetadata.remoteCwd : "/workspace",
      } : {}),
      ${resume}`);
const pending = file.replace(/\.js$/, '.agc-pending.js');
fs.writeFileSync(pending, patched, {flag:'wx',mode:0o644});
cp.execFileSync(process.execPath, ['--check', pending]);
fs.copyFileSync(file, file + '.upstream', fs.constants.COPYFILE_EXCL);
fs.renameSync(pending, file);
console.log('Added default workspace root to new and resumed sandbox-cr leases.');
