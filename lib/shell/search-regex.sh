#!/bin/sh

component='[][[:alnum:]_.#$%&+=@"-]'
slash_component="(/$component+)"
dot_directory='\.\.?'

# A period or double quote inside a path is literal. In unquoted text, leave
# trailing periods and double quotes out of the filename.
filename_end='[][[:alnum:]_#$%&+=@-]'
filename="($component*$filename_end|$dot_directory)"
extension_file="$component*\.$component*$filename_end"

position=':[0-9]+(:[0-9]+)?'
# A line or column must not end inside a word such as 12ms. Keep the explicit
# end-of-line alternative alongside the word boundary.
unquoted_position="$position(\>|$)"

word_component='[[:alnum:]_][.[:alnum:]~_"-]*'
first_component="($dot_directory|~|\.?$word_component)"

# A slash makes a path recognizable when it has an extension, a line
# number, at least two slashes, or an explicit directory prefix or suffix.
qualified_file="$slash_component*/($extension_file|$component+$unquoted_position)"
deep_path="$slash_component+/$filename"
directory="$slash_component+/"
qualified_path="$first_component?($qualified_file|$deep_path|$directory)"
relative_file="$dot_directory/$filename"
executable_path="(bin|sbin|libexec)/$filename"
bare_location="$component+\.$component+$position:"
cmake_location="CMakeLists\.txt$unquoted_position"

# Require a separator before an unquoted path so URL slashes can't start a
# match. The open command strips the leading separator before opening the path.
# Leave trailing separators for the next path: tmux can't overlap matches.
#
# Match filename characters to the end so punctuation such as a final - stays
# in the match. The old \> word-end assertion alone also missed filenames at
# end of line with macOS tmux's BSD regex engine, though directories still
# matched. Linux tmux tests did not reproduce that failure.
separator='(^|[[:space:]"])'
unquoted_path="$separator($qualified_path|$relative_file|$executable_path|$bare_location|$cmake_location)"

# Diagnostic formats emitted by compilers, test runners, and stack traces.
diagnostic_file='[][[:alnum:]_./~#$%&+=@"-]+'
parenthesized_colon="\\($diagnostic_file($position)\\)"
comma_position="$diagnostic_file\\([0-9]+,[0-9]+\\)"
parenthesized_comma="\\($comma_position\\)"
traceback="File \"$diagnostic_file\", line [0-9]+"
line_word="$component+\\.$component+ line [0-9]+:"

diagnostic_candidate="($parenthesized_colon|$parenthesized_comma|$comma_position|$traceback|$line_word)"

# Single quotes let a filename contain spaces or stand alone without a directory.
quoted_path='[][[:alnum:]_./~#$%&+=@" -]'
quoted_file="($quoted_path*/$quoted_path+|$quoted_path*\\.$quoted_path+)"
single_quoted="'$quoted_file($position)?'"

regex="($diagnostic_candidate|$single_quoted|$unquoted_path)"

# Behavioral coverage uses tmux's regex engine directly; see
# tests/tmux/search_regex_test.py.
printf '%s\n' "$regex"
