#!/bin/sh
set -eu
cd /workspace
mkdir -p repo
cd repo
if [ ! -e .git/HEAD ]; then
  cp /opt/demo/sum.sh /opt/demo/sum.test.sh .
  git init -q
  git add sum.sh sum.test.sh
  git -c user.name='AGC Demo' -c user.email='agc@example.invalid' commit -qm 'Add intended failing fixture'
fi
