import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
import asyncio
import subprocess
import sys
import os
from pathlib import Path
import logging
from datetime import datetime

class AgentLauncher:
    def __init__(self, root):
        self.root = root
        self.root.title("Codex Agent - Mindrift Automation")
        self.root.geometry("900x700")
        self.root.configure(bg="#1e1e1e")
        
        self.process = None
        self.is_running = False
        
        self._build_ui()
        self._load_logs()
    
    def _build_ui(self):
        """Construye interfaz"""
        
        # Header
        header = tk.Frame(self.root, bg="#0d47a1", height=80)
        header.pack(fill=tk.X)
        
        title = tk.Label(
            header,
            text="🤖 CODEX AGENT - Mindrift Automation",
            font=("Segoe UI", 18, "bold"),
            bg="#0d47a1",
            fg="white"
        )
        title.pack(pady=10)
        
        # Status
        self.status_label = tk.Label(
            header,
            text="Status: STOPPED ",
            font=("Segoe UI", 11),
            bg="#0d47a1",
            fg="#ffeb3b"
        )
        self.status_label.pack()
        
        # Controls
        controls = tk.Frame(self.root, bg="#1e1e1e")
        controls.pack(fill=tk.X, padx=10, pady=10)
        
        self.start_btn = tk.Button(
            controls,
            text=" START AGENT",
            command=self._start_agent,
            bg="#4caf50",
            fg="white",
            font=("Segoe UI", 11, "bold"),
            padx=20,
            pady=10,
            cursor="hand2"
        )
        self.start_btn.pack(side=tk.LEFT, padx=5)
        
        self.stop_btn = tk.Button(
            controls,
            text=" STOP AGENT",
            command=self._stop_agent,
            bg="#f44336",
            fg="white",
            font=("Segoe UI", 11, "bold"),
            padx=20,
            pady=10,
            cursor="hand2",
            state=tk.DISABLED
        )
        self.stop_btn.pack(side=tk.LEFT, padx=5)
        
        self.clear_btn = tk.Button(
            controls,
            text="🗑 CLEAR LOGS",
            command=self._clear_logs,
            bg="#ff9800",
            fg="white",
            font=("Segoe UI", 10),
            padx=15,
            pady=10,
            cursor="hand2"
        )
        self.clear_btn.pack(side=tk.LEFT, padx=5)
        
        # Logs
        logs_label = tk.Label(
            self.root,
            text="📊 Live Logs",
            font=("Segoe UI", 12, "bold"),
            bg="#1e1e1e",
            fg="white"
        )
        logs_label.pack(anchor=tk.W, padx=10, pady=(10, 0))
        
        self.logs_text = scrolledtext.ScrolledText(
            self.root,
            height=25,
            bg="#2d2d2d",
            fg="#00ff00",
            font=("Courier New", 9),
            insertbackground="white"
        )
        self.logs_text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        
        # Footer
        footer = tk.Frame(self.root, bg="#1e1e1e")
        footer.pack(fill=tk.X, padx=10, pady=5)
        
        self.info_label = tk.Label(
            footer,
            text="Ready to start. Click START AGENT.",
            font=("Segoe UI", 9),
            bg="#1e1e1e",
            fg="#90caf9"
        )
        self.info_label.pack(anchor=tk.W)
    
    def _start_agent(self):
        """Inicia el agente"""
        if self.is_running:
            messagebox.showwarning("Warning", "Agent already running")
            return
        
        try:
            # Abre Edge en CDP primero (optional)
            self._log("🌐 Starting Edge in CDP mode...")
            edge_script = Path(__file__).parent.parent / "scripts" / "start_edge_cdp.ps1"
            
            if not edge_script.exists():
                self._log(" Edge script not found")
                # continue anyway; the agent can connect to an existing CDP instance
            
            # Inicia agente
            self._log("🚀 Starting agent...")
            
            self.process = subprocess.Popen(
                [sys.executable, "-m", "app.main"],
                cwd=Path(__file__).parent.parent,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True
            )
            
            self.is_running = True
            self._update_status("RUNNING", "#4caf50")
            self.start_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.NORMAL)
            self._log(" Agent started successfully")
            
            # Lee logs en background
            self.root.after(100, self._read_logs)
            
        except Exception as e:
            self._log(f" Error starting agent: {e}")
            messagebox.showerror("Error", f"Failed to start agent: {e}")
    
    def _stop_agent(self):
        """Detiene el agente"""
        if not self.process:
            return
        
        try:
            self._log(" Stopping agent...")
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except Exception:
                try:
                    self.process.kill()
                except Exception:
                    pass
            
            self.is_running = False
            self._update_status("STOPPED", "#f44336")
            self.start_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self._log(" Agent stopped")
            
        except Exception as e:
            self._log(f" Error stopping agent: {e}")
    
    def _read_logs(self):
        """Lee logs del proceso"""
        if not self.process:
            return
        
        try:
            # Non-blocking read line
            line = self.process.stdout.readline()
            if line:
                self._log(line.rstrip())
                self.root.after(100, self._read_logs)
            elif self.is_running:
                self.root.after(500, self._read_logs)
            else:
                self.is_running = False
                self._update_status("STOPPED", "#f44336")
                
        except Exception:
            # Ignore read errors but log
            self._log(" Log read error")
    
    def _log(self, message):
        """Añade mensaje a logs"""
        timestamp = datetime.now().strftime("%H:%M:%S")
        log_message = f"[{timestamp}] {message}\n"
        try:
            self.logs_text.insert(tk.END, log_message)
            self.logs_text.see(tk.END)
            self.root.update()
        except Exception:
            # If UI update fails, print to stdout as fallback
            print(log_message)
    
    def _clear_logs(self):
        """Limpia logs"""
        self.logs_text.delete(1.0, tk.END)
    
    def _update_status(self, status, color):
        """Actualiza status"""
        emoji = "🟢" if "RUNNING" in status else "🔴"
        self.status_label.config(
            text=f"Status: {status} {emoji}",
            fg=color
        )
    
    def _load_logs(self):
        """Carga logs anteriores"""
        log_file = Path(__file__).parent.parent / "logs" / "agent.log"
        if log_file.exists():
            try:
                with open(log_file, 'r', encoding='utf-8', errors='ignore') as f:
                    lines = f.readlines()[-200:]  # Últimas 200 líneas
                    for line in lines:
                        self.logs_text.insert(tk.END, line)
                self.logs_text.see(tk.END)
            except Exception:
                pass

if __name__ == "__main__":
    root = tk.Tk()
    app = AgentLauncher(root)
    root.mainloop()
