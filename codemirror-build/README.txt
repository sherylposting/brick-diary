src/static/vendor/codemirror.js was made from the files here. The diary does not need this folder
to run. To rebuild it, for example for a newer version, install Node.js and run in this folder:

  npm ci --ignore-scripts
  npx esbuild entry.js --bundle --minify --format=iife --global-name=CM --charset=utf8 --outfile=../src/static/vendor/codemirror.js

Then run the tests. "npm ci" uses exactly the versions listed in package-lock.json.
