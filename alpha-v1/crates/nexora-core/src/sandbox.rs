use std::process::{Child, Command};

use crate::Result;

/// Resource limits applied to sandboxed child processes.
#[derive(Debug, Default, Clone, Copy)]
pub struct SandboxLimits {
    pub memory_mb: Option<u64>,
    pub cpu_seconds: Option<u64>,
}

/// Handle to a spawned child process supervised by [`ProcessSandbox`].
pub struct SandboxedChild {
    child: Child,
    #[cfg(windows)]
    _job: Option<windows_job::JobHandle>,
}

impl SandboxedChild {
    /// Return the OS process ID.
    pub fn id(&self) -> u32 {
        self.child.id()
    }

    /// Non-blocking check whether the child has exited.
    pub fn try_wait(&mut self) -> Result<Option<std::process::ExitStatus>> {
        Ok(self.child.try_wait()?)
    }

    /// Terminate the child process (and its process group/job tree).
    pub fn kill(&mut self) -> Result<()> {
        #[cfg(unix)]
        {
            // Negative PID targets the entire process group created via setpgid(0, 0).
            let pid = self.child.id() as libc_like::pid_t;
            unsafe {
                libc_like::kill(-pid, libc_like::SIGKILL);
            }
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
        Ok(())
    }
}

impl Drop for SandboxedChild {
    fn drop(&mut self) {
        let _ = self.kill();
    }
}

/// Cross-platform abstraction for spawning and isolating child processes.
pub trait ProcessSandbox: Send + Sync {
    fn spawn(&self, cmd: &mut Command, limits: SandboxLimits) -> Result<SandboxedChild>;
}

/// Default OS-native implementation of [`ProcessSandbox`].
#[derive(Debug, Default, Clone, Copy)]
pub struct OsProcessSandbox;

impl ProcessSandbox for OsProcessSandbox {
    fn spawn(&self, cmd: &mut Command, limits: SandboxLimits) -> Result<SandboxedChild> {
        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            let mem_bytes = limits.memory_mb.map(|mb| mb.saturating_mul(1024 * 1024));
            let cpu_secs = limits.cpu_seconds;
            unsafe {
                cmd.pre_exec(move || {
                    if libc_like::setpgid(0, 0) != 0 {
                        return Err(std::io::Error::last_os_error());
                    }
                    if let Some(bytes) = mem_bytes {
                        let rlim = libc_like::rlimit {
                            rlim_cur: bytes,
                            rlim_max: bytes,
                        };
                        let _ = libc_like::setrlimit(libc_like::RLIMIT_AS, &rlim);
                    }
                    if let Some(secs) = cpu_secs {
                        let rlim = libc_like::rlimit {
                            rlim_cur: secs,
                            rlim_max: secs,
                        };
                        let _ = libc_like::setrlimit(libc_like::RLIMIT_CPU, &rlim);
                    }
                    Ok(())
                });
            }
            let child = cmd.spawn()?;
            Ok(SandboxedChild { child })
        }

        #[cfg(windows)]
        {
            let _ = limits; // Job object memory quotas can be attached here when enforced.
            let job = windows_job::JobHandle::create_kill_on_close()?;
            let child = cmd.spawn()?;
            job.assign_process(&child)?;
            Ok(SandboxedChild {
                child,
                _job: Some(job),
            })
        }

        #[cfg(not(any(unix, windows)))]
        {
            let _ = limits;
            let child = cmd.spawn()?;
            Ok(SandboxedChild { child })
        }
    }
}

#[cfg(unix)]
mod libc_like {
    pub type pid_t = i32;
    pub const SIGKILL: i32 = 9;
    #[cfg(target_os = "macos")]
    pub const RLIMIT_CPU: i32 = 0;
    #[cfg(target_os = "linux")]
    pub const RLIMIT_CPU: i32 = 0;
    #[cfg(target_os = "macos")]
    pub const RLIMIT_AS: i32 = 5;
    #[cfg(target_os = "linux")]
    pub const RLIMIT_AS: i32 = 9;

    #[repr(C)]
    pub struct rlimit {
        pub rlim_cur: u64,
        pub rlim_max: u64,
    }

    unsafe extern "C" {
        pub fn setpgid(pid: pid_t, pgid: pid_t) -> i32;
        pub fn kill(pid: pid_t, sig: i32) -> i32;
        pub fn setrlimit(resource: i32, rlp: *const rlimit) -> i32;
    }
}

#[cfg(windows)]
mod windows_job {
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;

    use crate::{NexoraError, Result};

    type Handle = *mut core::ffi::c_void;

    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS: u32 = 9;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x0000_2000;

    #[repr(C)]
    #[derive(Default)]
    struct IoCounters {
        read_operation_count: u64,
        write_operation_count: u64,
        other_operation_count: u64,
        read_transfer_count: u64,
        write_transfer_count: u64,
        other_transfer_count: u64,
    }

    #[repr(C)]
    #[derive(Default)]
    struct JobObjectBasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct JobObjectExtendedLimitInformation {
        basic_limit_information: JobObjectBasicLimitInformation,
        io_info: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn CreateJobObjectW(lp_job_attributes: *const core::ffi::c_void, lp_name: *const u16) -> Handle;
        fn SetInformationJobObject(
            h_job: Handle,
            job_object_information_class: u32,
            lp_job_object_information: *const core::ffi::c_void,
            cb_job_object_information_length: u32,
        ) -> i32;
        fn AssignProcessToJobObject(h_job: Handle, h_process: Handle) -> i32;
        fn CloseHandle(h_object: Handle) -> i32;
    }

    pub struct JobHandle(Handle);

    unsafe impl Send for JobHandle {}
    unsafe impl Sync for JobHandle {}

    impl JobHandle {
        pub fn create_kill_on_close() -> Result<Self> {
            let handle = unsafe { CreateJobObjectW(core::ptr::null(), core::ptr::null()) };
            if handle.is_null() {
                return Err(NexoraError::Io(std::io::Error::last_os_error()));
            }

            let mut info = JobObjectExtendedLimitInformation::default();
            info.basic_limit_information.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;

            let ok = unsafe {
                SetInformationJobObject(
                    handle,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
                    (&raw const info).cast(),
                    size_of::<JobObjectExtendedLimitInformation>() as u32,
                )
            };
            if ok == 0 {
                let err = std::io::Error::last_os_error();
                unsafe { CloseHandle(handle) };
                return Err(NexoraError::Io(err));
            }

            Ok(Self(handle))
        }

        pub fn assign_process(&self, child: &Child) -> Result<()> {
            let ok = unsafe { AssignProcessToJobObject(self.0, child.as_raw_handle()) };
            if ok == 0 {
                return Err(NexoraError::Io(std::io::Error::last_os_error()));
            }
            Ok(())
        }
    }

    impl Drop for JobHandle {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe { CloseHandle(self.0) };
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sandbox_spawns_and_kills_child() {
        let sandbox = OsProcessSandbox;
        #[cfg(windows)]
        let mut cmd = {
            let mut c = Command::new("cmd");
            c.args(["/C", "ping -n 10 127.0.0.1 > nul"]);
            c
        };
        #[cfg(unix)]
        let mut cmd = {
            let mut c = Command::new("sleep");
            c.arg("10");
            c
        };

        let mut child = sandbox.spawn(&mut cmd, SandboxLimits::default()).expect("spawn");
        assert!(child.id() > 0);
        assert!(child.try_wait().unwrap().is_none());
        child.kill().unwrap();
    }
}
