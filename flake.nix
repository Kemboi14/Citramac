{
  description = "Citramac dev shell: Django backend (uv), React frontend (Node 22), infra tools";

  inputs.nixpkgs.url = "https://channels.nixos.org/nixos-unstable/nixexprs.tar.xz";

  outputs =
    { nixpkgs, ... }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShellNoCC {
          packages = with pkgs; [
            uv
            ruff
            pyright
            nodejs_22
            postgresql_16 # psql client
            redis # redis-cli
            pre-commit
            opentofu
            kubectl
            kustomize
          ];
          # uv provides the interpreter (from .python-version): its manylinux
          # wheels (numpy, torch, psycopg…) load Arch's system libraries, which
          # a Nix-built Python cannot see.
          UV_PYTHON_PREFERENCE = "only-managed";
          shellHook = ''
            if [ -d "$PWD/backend/.venv" ]; then
              export VIRTUAL_ENV="$PWD/backend/.venv"
              export PATH="$VIRTUAL_ENV/bin:$PWD/frontend/node_modules/.bin:$PATH"
            else
              echo "no backend/.venv yet: uv venv -p 3.12 backend/.venv && uv pip install -p backend/.venv -r backend/requirements/dev.txt" >&2
            fi
          '';
        };
      });

      formatter = forAllSystems (pkgs: pkgs.nixfmt-tree);
    };
}
