//! A model file opened for reading only.

use std::fs::{File, OpenOptions};
use std::io;
use std::path::{Path, PathBuf};
use std::sync::Arc;

use contracts::{Context, EngineError, Result};

#[derive(Debug, Clone)]
pub struct Blob {
    file: Arc<File>,
    path: PathBuf,
    len: u64,
}

impl Blob {
    pub fn open(path: &Path) -> Result<Self> {
        let mut options = OpenOptions::new();
        options.read(true);
        #[cfg(windows)]
        {
            // Other programs may read, rename or delete the file while it is open here,
            // but not write to it.
            use std::os::windows::fs::OpenOptionsExt;
            const FILE_SHARE_READ: u32 = 1;
            const FILE_SHARE_DELETE: u32 = 4;
            options.share_mode(FILE_SHARE_READ | FILE_SHARE_DELETE);
        }
        let file = options.open(path).at(path.display())?;
        let info = file.metadata().at(path.display())?;
        if !info.is_file() {
            return Err(EngineError::invalid_request("not a regular file")).at(path.display());
        }
        Ok(Self {
            file: Arc::new(file),
            path: path.to_owned(),
            len: info.len(),
        })
    }

    /// Opens the same file once more. Windows runs the reads of one handle one after another, so
    /// each thread that reads at the same time needs its own.
    pub fn reopen(&self) -> Result<Self> {
        let other = Self::open(&self.path)?;
        let changed = |blob: &Self| -> Result<_> { Ok(blob.file.metadata()?.modified()?) };
        if other.len != self.len || changed(&other)? != changed(self)? {
            return Err(EngineError::invalid_artifact("the file was replaced"))
                .at(self.path.display());
        }
        Ok(other)
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    pub fn len(&self) -> u64 {
        self.len
    }

    pub fn is_empty(&self) -> bool {
        self.len == 0
    }

    /// Fills `buffer` with the bytes that start at `offset`. A short read is an error.
    ///
    /// The position is part of the call, so several threads can share this handle.
    pub fn read_exact_at(&self, buffer: &mut [u8], offset: u64) -> Result<()> {
        let mut done = 0;
        while done < buffer.len() {
            match self.read_at(&mut buffer[done..], offset + done as u64) {
                Ok(0) => {
                    return Err(EngineError::invalid_artifact(format!(
                        "the file ends at byte {}, before the {} bytes at {offset}",
                        self.len,
                        buffer.len()
                    )));
                }
                Ok(count) => done += count,
                Err(error) if error.kind() == io::ErrorKind::Interrupted => {}
                Err(error) => return Err(error).at(format_args!("reading byte {offset}")),
            }
        }
        Ok(())
    }

    #[cfg(windows)]
    fn read_at(&self, buffer: &mut [u8], offset: u64) -> io::Result<usize> {
        std::os::windows::fs::FileExt::seek_read(self.file.as_ref(), buffer, offset)
    }

    #[cfg(unix)]
    fn read_at(&self, buffer: &mut [u8], offset: u64) -> io::Result<usize> {
        std::os::unix::fs::FileExt::read_at(self.file.as_ref(), buffer, offset)
    }
}
