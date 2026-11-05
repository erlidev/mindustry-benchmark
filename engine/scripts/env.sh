# Source this file: exports JAVA_HOME / PATH for the project-local JDK 17.
_MDB_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")/../.." && pwd)"
export MDB_ROOT="$_MDB_ROOT"
export JAVA_HOME="$_MDB_ROOT/.tools/jdk-17"
export PATH="$JAVA_HOME/bin:$PATH"
export GRADLE_USER_HOME="${GRADLE_USER_HOME:-$_MDB_ROOT/.tools/gradle-home}"
unset _MDB_ROOT
