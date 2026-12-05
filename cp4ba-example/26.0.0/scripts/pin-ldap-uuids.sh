#!/usr/bin/env bash
# Write the current entryUUID of every Starter LDAP entry into the LDIF Secret, so that OpenLDAP
# gives the users the same IDs after every restart.
#
# Usage: pin-ldap-uuids.sh [NAMESPACE]          (default: cp4ba-starter)
#
# Run it ONCE, after the CP4BA install and before the first backup. Running it again is safe: it
# changes nothing when the Secret already holds the IDs of the running directory.
#
# Why: the Starter OpenLDAP (Deployment icp4adeploy-openldap-deploy) keeps its database in an
# emptyDir. At every start it loads the Secret icp4adeploy-openldap-customldif again with slapadd,
# which gives every entry a NEW entryUUID unless the LDIF sets one. FileNet stores users and
# groups in its permissions by this entryUUID, not by name. scale-down.sh and scale-up.sh restart
# OpenLDAP at every backup and every restore, so without this script cp4admin loses its rights
# on every existing document and folder (FNRCE0001E: E_ACCESS_DENIED). See README.md §6.1.
#
# The Secret is in the CP4BA namespace, so it is in every restore point: a restore or a disaster
# recovery brings the same IDs back.
#
# What it does:
#   1. Read dn and entryUUID of every entry from the running OpenLDAP.
#   2. In the LDIF of the Secret, set the entryUUID line of every entry to that value (add it, or
#      replace it). Stop if an entry of the LDIF is missing from the directory.
#   3. Patch the Secret if the LDIF changed. No restart is needed: the running directory already
#      has these IDs.
#
# Works with the bash 3.2 shipped with macOS.
set -euo pipefail

NS="${1:-cp4ba-starter}"
SECRET=icp4adeploy-openldap-customldif
KEY=ldap_user.ldif
DEPLOY=icp4adeploy-openldap-deploy

log() { echo "[$(date +%H:%M:%S)] $*"; }

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

log "1. Read the entryUUIDs from the running OpenLDAP"
# The Starter image listens on 1389 inside the pod and allows anonymous reads.
kubectl exec -n "$NS" "deploy/$DEPLOY" -- \
  ldapsearch -x -LLL -o ldif-wrap=no -H ldap://127.0.0.1:1389 -b dc=example,dc=org \
  "(objectClass=*)" dn entryUUID \
  | awk 'tolower($1)=="dn:"{dn=tolower(substr($0,5))} tolower($1)=="entryuuid:"{print dn "\t" $2}' \
  > "$TMP/uuids.tsv"
log "  $(wc -l < "$TMP/uuids.tsv" | tr -d ' ') entries"

log "2. Set the entryUUIDs in the LDIF of secret/$SECRET"
kubectl get secret "$SECRET" -n "$NS" -o json | jq -r --arg k "$KEY" '.data[$k]' | base64 -d \
  > "$TMP/old.ldif"
# Drop any existing entryUUID line, and add the current one right after each dn line.
awk -v map="$TMP/uuids.tsv" '
  BEGIN { FS="\t"; while ((getline l < map) > 0) { split(l, a, "\t"); u[a[1]] = a[2] } FS=" " }
  tolower($1) == "entryuuid:" { next }
  { print }
  tolower($1) == "dn:" {
    dn = tolower(substr($0, 5))
    if (!(dn in u)) { print "missing in the directory: " dn > "/dev/stderr"; bad = 1; next }
    print "entryUUID: " u[dn]
  }
  END { exit bad }' "$TMP/old.ldif" > "$TMP/new.ldif"
log "  $(grep -c '^dn:' "$TMP/new.ldif") entries in the LDIF"

if cmp -s "$TMP/old.ldif" "$TMP/new.ldif"; then
  log "3. The Secret already holds the current IDs. Nothing to do."
  exit 0
fi

log "3. Patch secret/$SECRET"
kubectl patch secret "$SECRET" -n "$NS" --type=merge \
  -p "{\"data\":{\"$KEY\":\"$(base64 < "$TMP/new.ldif" | tr -d '\n')\"}}" >/dev/null
log "Done. OpenLDAP keeps these IDs at its next restart."
