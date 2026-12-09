# shadcn/ui components

Copied from the shadcn/ui registry (`apps/v4/registry/new-york-v4/ui`) at tag `shadcn@4.24.1`
(commit a3ba5d44947e53034ac124f728e20b3b5b20e53f), which is what `npx shadcn@4.24.1 add` installs.
The CLI could not reach ui.shadcn.com from the build environment, so the files were taken from the
same source by git. Only imports were adapted: `cn` from `../../lib/utils`, and `Slot` from the pinned
`@radix-ui/react-slot` instead of the `radix-ui` meta-package. Review changes here like our own code.
