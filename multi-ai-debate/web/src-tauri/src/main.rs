
use std::{process::{Command,Child,Stdio},sync::Mutex};
use tauri::Manager;
struct Server(Mutex<Option<Child>>);
fn main(){
 tauri::Builder::default().setup(|app|{
   let child=app.path().resource_dir().ok()
     .map(|dir| dir.join("binaries").join("debate-server.exe"))
     .filter(|p| p.exists())
     .and_then(|path| Command::new(path).stdout(Stdio::null()).stderr(Stdio::null()).spawn().ok());
   app.manage(Server(Mutex::new(child)));
   Ok(())
 }).on_window_event(|window,event|{
   if let tauri::WindowEvent::CloseRequested{..}=event {
     if let Some(state)=window.app_handle().try_state::<Server>() {
       if let Ok(mut guard)=state.0.lock(){ if let Some(mut child)=guard.take(){ let _=child.kill(); } }
     }
   }
 }).run(tauri::generate_context!()).expect("启动桌面程序失败");
}
