#!/usr/bin/env bash
echo 'setup qwenpaw code-reviewer agent and deps'
# pip install httpx
if
# install glab
if ! command -v glab &> /dev/null; then
  echo "glab 未安装，开始安装..."
  curl -sSL "https://raw.githubusercontent.com/upciti/wakemeops/main/assets/install_repository" | sudo bash
  sudo apt install glab

fi