#!/bin/bash
# SQL Server ditautkan ke OpenLDAP 2.5 (Ubuntu 22.04) hanya untuk login Active Directory, yang tidak dipakai di lab.
# Buat pustaka pengganti yang selalu gagal, supaya ia bisa menyala di Ubuntu 24.04. Pakai: make-stub.sh SQLSERVR FOLDER
set -euo pipefail
for lib in ldap lber; do
  { echo 'int ber_pvt_opt_on __attribute__((weak));'
    readelf -Ws --dyn-syms "$1" | sed -n 's/.*FUNC .* \(\(ldap\|ber\)_[a-z0-9_]*\)@OPENLDAP_2.5.*/\1/p' | sort -u |
      sed 's/.*/long &(void){return -1;}/'; } > "$2/$lib.c"
  echo 'OPENLDAP_2.5 { global: *; };' > "$2/$lib.map"
  gcc -shared -fPIC -fno-builtin -Wl,-soname,lib$lib-2.5.so.0 -Wl,--version-script,"$2/$lib.map" -o "$2/lib$lib-2.5.so.0" "$2/$lib.c"
  rm "$2/$lib.c" "$2/$lib.map"
done
