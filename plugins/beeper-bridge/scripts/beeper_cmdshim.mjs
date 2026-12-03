/**
 * Argument policy for Beeper CLI shims that have to run through cmd.exe on Windows.
 *
 * An npm `beeper.cmd` shim is bypassed (its JS target runs under node directly). Any other `.cmd` /
 * `.bat` shim, or an extensionless `beeper` found on PATH, goes through `cmd.exe /d /s /c`, and a
 * batch file re-parses `%*`, which can undo ^-escaping (the "BatBadBut" class). Arguments holding
 * characters that survive that re-parse as syntax are refused instead of escaped.
 *
 * Importing this module has no side effects (tests/js/beeper_cmdshim.test.mjs imports it directly).
 */

// Each argument reaches the batch file wrapped in double quotes, which keep & | < > ^ literal when
// %* is re-expanded. What breaks out is a " (ends the quoting), % (expands a variable even inside
// quotes) and CR/LF/NUL (end the command line). `!` is left alone: delayed expansion is off under
// cmd /d, and Matrix room IDs start with it.
const UNSAFE_FOR_BATCH = /[%"\r\n\0]/;

export function cmdShimArgError(args) {
  for (const arg of args) {
    if (UNSAFE_FOR_BATCH.test(String(arg))) {
      return (
        "This Beeper CLI is a batch-file shim run through cmd.exe, which cannot pass an argument containing " +
        '% or " or a line break safely. Install the npm package @beeper/cli (its beeper.cmd is run ' +
        "under node directly) or use beeper.exe, or remove those characters."
      );
    }
  }
  return "";
}
