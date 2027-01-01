; Names of the model files this build really carries, read from the payload folders.
; A build without model files, also with the "__none__" placeholder, gets an empty list.
#define BundledModelFiles "|"
#define BundledFind 0
#define BundledFound 0
#sub AddBundledModelFile
  #expr BundledModelFiles = BundledModelFiles + FindGetFileName(BundledFind) + "|"
#endsub
#if ModelPayloadSubdir != ""
  #for {BundledFound = BundledFind = FindFirst(AddBackslash(SourcePath) + "payload\" + ModelPayloadSubdir + "\*", 0); BundledFound; BundledFound = FindNext(BundledFind)} AddBundledModelFile
  #if BundledFind
    #expr FindClose(BundledFind)
  #endif
#endif
#if DrumsepModelPayloadSubdir != ""
  #for {BundledFound = BundledFind = FindFirst(AddBackslash(SourcePath) + "payload\" + DrumsepModelPayloadSubdir + "\*", 0); BundledFound; BundledFound = FindNext(BundledFind)} AddBundledModelFile
  #if BundledFind
    #expr FindClose(BundledFind)
  #endif
#endif
