#!/usr/bin/env bash
# Builtins only below: under MSYS the cost of a render is almost all process
# startup, so every fork or $( ) subshell is worth avoiding.
IFS= read -r -d '' input

command -v jq >/dev/null 2>&1 || { printf 'usage: jq not installed'; exit 0; }

# Home in Windows form. jq derives the MSYS form (/c/Users/...) from it rather
# than being handed $HOME, because MSYS rewrites any /c/... argument passed to a
# native exe like jq back into C:/..., so that form never arrives intact.
winhome=${USERPROFILE:-$HOME}; winhome=${winhome//\\//}

IFS=$'\t' read -r model effort cwd proj gdir pdir h5p h5r d7p d7r ctx < <(jq -rb \
  --arg home "$winhome" '
  def tidy: gsub("\\\\"; "/") as $p
    | ($p | ascii_downcase) as $lp
    | ($home | ascii_downcase) as $w
    | first(($w, ($w | sub("^(?<d>[a-z]):"; "/\(.d)"))) as $h
        | select($h != "" and ($lp == $h or ($lp | startswith($h + "/"))))
        | "~" + $p[($h | length):]) // $p;
  [ (.model.display_name // .model.id // "-"),
    (.effort.level // "-"),
    ((.workspace.current_dir // .cwd // "-") | tidy),
    ((.workspace.project_dir // "-") | tidy),
    ((.workspace.current_dir // .cwd // "-") | gsub("\\\\"; "/")),
    ((.workspace.project_dir // "-") | gsub("\\\\"; "/")),
    (.rate_limits.five_hour.used_percentage      // "-"),
    (.rate_limits.five_hour.resets_at            // "-"),
    (.rate_limits.seven_day.used_percentage      // "-"),
    (.rate_limits.seven_day.resets_at            // "-"),
    (.context_window.used_percentage
       // (if (.context_window.remaining_percentage | type) == "number"
           then (100 - .context_window.remaining_percentage) else null end)
       // "-") ] | @tsv' <<<"$input" 2>/dev/null)
cr=$'\r'

if [ "${BASH_VERSINFO[0]}" -gt 4 ] || { [ "${BASH_VERSINFO[0]}" -eq 4 ] && [ "${BASH_VERSINFO[1]}" -ge 2 ]; }; then
  tmode=printf
elif date -d @0 +%s >/dev/null 2>&1; then tmode=gnu
else tmode=bsd; fi

fmt_time() {
  ftime=''
  local e=${1%%.*}
  case $e in ''|*[!0-9]*) return 1;; esac
  case $tmode in
    printf) printf -v ftime "%($2)T" "$e" 2>/dev/null;;
    gnu)    ftime=$(date -d "@$e" "+$2" 2>/dev/null);;
    *)      ftime=$(date -r "$e" "+$2" 2>/dev/null);;
  esac
}

# ramp scale: 0.8
RAMP=(
  "132;222;122" "133;221;121" "135;221;120" "137;221;118" "138;221;117" "140;220;116" "142;220;114" "143;220;113" "145;220;112" "146;219;110"
  "148;219;109" "150;219;108" "151;218;107" "153;218;105" "154;218;104" "156;217;103" "157;217;101" "159;217;100" "160;216;99" "162;216;97"
  "163;216;96" "165;215;95" "166;215;93" "167;215;92" "169;214;91" "170;214;90" "172;214;88" "173;213;87" "175;213;86" "176;213;84"
  "177;212;83" "179;212;82" "180;212;81" "181;211;79" "183;211;78" "184;210;77" "185;210;76" "187;210;74" "188;209;73" "189;209;72"
  "191;208;71" "192;208;69" "193;208;68" "194;207;67" "196;207;66" "197;206;65" "198;206;64" "199;206;62" "201;205;61" "202;205;60"
  "203;204;59" "205;202;55" "207;200;50" "209;198;46" "211;195;41" "212;193;36" "214;191;31" "216;189;26" "217;186;21" "219;184;15"
  "220;182;8" "222;179;1" "223;177;0" "224;175;0" "225;173;0" "226;170;0" "227;168;0" "228;166;0" "229;164;0" "230;161;0"
  "230;159;0" "231;157;0" "232;154;0" "233;152;0" "234;150;2" "234;147;7" "234;145;13" "235;143;19" "235;141;23" "235;139;27"
  "235;136;31" "236;133;29" "236;130;27" "237;127;25" "237;124;24" "238;121;24" "238;118;24" "238;114;24" "238;111;25" "239;108;26"
  "239;104;28" "239;101;30" "239;97;32" "239;94;35" "239;90;37" "238;86;40" "238;83;42" "238;79;45" "237;75;48" "237;71;51"
  "236;67;53"
)

c_model='1;36' c_git='35' c_cwd='34' c_arrow='2'
# Ghostty is pinned to a dark theme whatever the system appearance.
if [[ $OSTYPE == darwin* && $TERM_PROGRAM != ghostty ]] &&
   [ "$(defaults read -g AppleInterfaceStyle 2>/dev/null)" != Dark ]; then
  c_model='1;38;2;0;127;152' c_git='38;2;140;76;212' c_cwd='38;2;0;113;209' c_arrow='38;2;110;119;129'
  RAMP=(
    "0;133;60" "0;133;59" "0;133;58" "0;134;56" "0;134;55" "0;134;54" "0;134;53" "0;134;52" "0;134;51" "0;134;49"
    "0;134;48" "0;134;47" "0;134;45" "0;134;44" "0;134;42" "0;134;41" "0;134;39" "0;134;37" "0;134;35" "0;134;33"
    "0;134;31" "0;135;29" "0;135;26" "0;135;23" "0;135;20" "0;135;17" "0;135;12" "0;135;6" "0;135;1" "6;135;0"
    "13;135;0" "64;130;0" "85;127;0" "99;124;0" "110;121;0" "119;118;0" "127;116;0" "134;113;0" "141;111;0" "148;108;0"
    "154;105;0" "161;101;0" "162;101;0" "162;101;0" "163;100;0" "163;100;0" "164;99;0" "165;99;0" "165;98;0" "166;98;0"
    "167;97;0" "168;97;0" "168;96;0" "169;96;0" "170;95;0" "170;95;0" "171;94;0" "172;93;0" "172;93;0" "173;92;0"
    "174;92;0" "175;91;0" "176;90;0" "176;89;0" "177;89;0" "178;88;0" "179;87;0" "180;86;0" "181;85;0" "182;84;0"
    "183;83;0" "184;82;0" "185;81;0" "186;80;0" "187;79;0" "188;78;0" "189;77;0" "190;76;0" "191;74;0" "192;73;0"
    "193;72;0" "194;70;0" "195;68;0" "196;66;0" "196;64;0" "197;62;0" "198;60;0" "199;57;0" "200;54;0" "201;52;0"
    "202;48;0" "203;45;0" "204;41;0" "205;36;0" "206;31;0" "208;24;0" "209;15;0" "210;0;0" "210;0;8" "209;0;16"
    "208;0;22"
  )
fi

pace() {
  local reset=${2%%.*}
  case $reset in ''|*[!0-9]*) return;; esac
  local now=${EPOCHSECONDS:-} start=$(( reset - $3 ))
  [ -n "$now" ] || if [ "$tmode" = printf ]; then printf -v now '%(%s)T' -1; else now=$(date +%s); fi
  local el=$(( now - start )) warmup=$(( $3 / 10 )) limit=100 close=80
  [ "$el" -lt "$warmup" ] || [ "$el" -gt "$3" ] && return
  local proj=$(( $1 * $3 / el )) out
  local ac=$'\033[38;2;'"${RAMP[$(( proj > limit ? limit : proj ))]}m"
  if [ "$proj" -gt "$limit" ]; then
    out=$(( start + el * 100 / $1 ))
    local left=$(( out - now ))
    if [ "$left" -le 0 ]; then out='hit limit'
    elif [ "$left" -lt 60 ]; then out='out <1min'
    elif [ "$left" -lt 3600 ]; then out="out ~$(( left / 60 ))min"
    else fmt_time "$out" "$4"; out="out ~$ftime"; fi
    printf -v pmark ' %s▲\033[0m' "$ac"
    printf -v ptail ' \033[2m(%s)\033[0m' "$out"
  elif [ "$proj" -ge "$close" ]; then printf -v pmark ' %s▶\033[0m' "$ac"
  else printf -v pmark ' %s▼\033[0m' "$ac"; fi
}

seg() {
  local pct=${2%%.*} when=''
  segout='' pmark='' ptail=''
  case $pct in ''|*[!0-9]*) return 1;; esac
  local v=$pct
  [ "$v" -gt 100 ] && v=100
  local c=$'\033[38;2;'"${RAMP[$v]}m"
  if [ "$3" != "-" ]; then
    fmt_time "$3" "$4"
    [ -n "$ftime" ] && when=" \033[${c_arrow}m→\033[0m \033[2m$ftime\033[0m"
  fi
  [ -n "$5" ] && [ "$3" != "-" ] && pace "$pct" "$3" "$5" "$4"
  printf -v segout '\033[2m%s:\033[0m %s%s%%\033[0m%s%b%s' "$1" "$c" "$pct" "$pmark" "$when" "$ptail"
}

usage=''
seg '5h'  "$h5p" "$h5r" '%H:%M'    18000  && usage="${usage:+$usage \033[2m·\033[0m }$segout"
seg '7d'  "$d7p" "$d7r" '%a %H:%M' 604800 && usage="${usage:+$usage \033[2m·\033[0m }$segout"
seg 'ctx' "$ctx" '-'    ''                && usage="${usage:+$usage \033[2m·\033[0m }$segout"
[ -z "$usage" ] && usage=$'\033[2musage: n/a (no rate-limit data in payload yet)\033[0m'

if [ "$effort" != "-" ] && [ -n "$effort" ]; then
  if [ "$model" = "-" ] || [ -z "$model" ]; then model=$effort
  else base=${model%% (*}; model="$base $effort${model#"$base"}"; fi
fi

rdline() { fl=''; read -r fl 2>/dev/null < "$1"; fl=${fl%"$cr"}; [ -n "$fl" ]; }

subparent() {
  local up=$2
  sparent=$1
  case $up in /*|[A-Za-z]:*) sparent=${up%%/.git/modules/*}; return;; esac
  while [ "${up#../}" != "$up" ]; do up=${up#../}; sparent=${sparent%/*}; done
}

gitinfo() {
  groot='' gbranch='' gwt='' gname=''
  local d=${1%/} gp graw
  until [ -e "$d/.git" ]; do
    [ "$d" = "${d%/*}" ] && return
    d=${d%/*}
  done
  gp=$d/.git
  if [ ! -d "$gp" ]; then
    rdline "$gp" || return
    case $fl in 'gitdir: '*) ;; *) return;; esac
    gp=${fl#gitdir: }; gp=${gp//\\//}; graw=$gp
    case $gp in /*|[A-Za-z]:*) ;; *) gp=$d/$gp;; esac
    case $gp in
      */.git/worktrees/*) gwt=worktree; gname=${gp%/.git/worktrees/*}; gname=${gname##*/};;
      */.git/modules/*) subparent "$d" "$graw"; gname="${sparent##*/} › ${d##*/}";;
    esac
  fi
  rdline "$gp/HEAD" || { gwt='' gname=''; return; }
  case $fl in
    'ref: '*) gbranch=${fl#ref: }; gbranch=${gbranch#refs/heads/};;
    *) gbranch=${fl:0:7};;
  esac
  [ -n "$gbranch" ] || return
  groot=$d
  [ -n "$gname" ] || gname=${d##*/}
  [ -n "$gname" ] || gname=/
}

line1=''
{ [ -n "$model" ] && [ "$model" != "-" ]; } && printf -v line1 '\033[%sm%s\033[0m' "$c_model" "$model"

gd=${gdir%/}; pd=${pdir%/}; groot=''
if [ "$gdir" != "-" ] && [ -n "$gdir" ]; then gitinfo "$gd"; fi
shopt -s nocasematch
if [ -n "$groot" ]; then
  printf -v tmp '\033[2mgit:\033[0m \033[%sm%s (%s)\033[0m' "$c_git" "$gname" "$gbranch"
  [ -n "$gwt" ] && { printf -v t2 ' \033[2m(%s)\033[0m' "$gwt"; tmp+=$t2; }
  line1="${line1:+$line1 \033[2m·\033[0m }$tmp"
  rel=${gd#"$groot"}; rel=${rel#/}
  printf -v dir '\033[2mcwd:\033[0m \033[%sm./%s\033[0m' "$c_cwd" "$rel"
  # Sliced by length, since ${x#pattern} would not ignore case.
  if [ "$pdir" != "-" ]; then
    case $pd in
      "$groot"|"$gd") tmp='';;
      "$groot"/*) printf -v tmp ' \033[2m(started in ./%s)\033[0m' "${pd:${#groot}+1}";;
      *) printf -v tmp ' \033[2m(started in %s)\033[0m' "$proj";;
    esac
    dir+=$tmp
  fi
  line1="$line1 \033[2m·\033[0m $dir"
elif [ "$cwd" != "-" ] && [ -n "$cwd" ]; then
  printf -v dir '\033[2mcwd:\033[0m \033[%sm%s\033[0m' "$c_cwd" "$cwd"
  case $proj in
    -|"$cwd") ;;
    *) printf -v tmp ' \033[2m(started in %s)\033[0m' "$proj"; dir+=$tmp;;
  esac
  line1="${line1:+$line1 \033[2m·\033[0m }$dir"
fi
[ -n "$line1" ] && printf '%b\n' "$line1"
printf '%b' "$usage"
